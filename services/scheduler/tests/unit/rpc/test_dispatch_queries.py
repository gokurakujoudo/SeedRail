"""Check condition-level adoption across nested funds and reruns."""

import asyncio
import json
from dataclasses import replace

import pytest
from scenarios.cash_scenario import CASH_WORKER, CUTOFF, MINUTE
from scenarios.settlement_scenario import make_settlement_key
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.seed_batches import SeedBatch
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    DependencyRule,
    TaskDependency,
    TaskSpec,
    TaskState,
)
from seedrail_scheduler.domain.execution_records import (
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
)
from seedrail_scheduler.rpc.dispatch_queries import DispatchQueries
from seedrail_scheduler.rpc.runtime_access import RuntimeAccess
from seedrail_scheduler.rpc.runtime_views import RuntimeViews
from seedrail_scheduler.rpc.worker_sessions import WorkerSessions
from seedrail_scheduler.store.service_runtime import ServiceRuntime

QUOTES = make_settlement_key("primary")
SPARE = make_settlement_key("standby")
NAV = make_settlement_key("valuation")
REPORT = make_settlement_key("report")


def read_trace(engine, eid, mode="dispatch", folders=("",), cells=600):
    """Query a desk with separate status and detail grants.

    :param engine: Local runtime.
    :param eid: Execution to inspect.
    :param mode: Current evaluation or historical dispatch.
    :param folders: Detail permissions.
    :param cells: Maximum displayed attempts.
    :returns: Public response.
    :raises ProtocolError: The grant or target is invalid.
    """
    view = RuntimeViews(WorkerSessions(engine), [CASH_WORKER.name])
    grants = json.dumps(dict(task_view=[""], read_formal=folders, read_temporary=[]))
    return asyncio.run(
        DispatchQueries(view).read_dispatch(eid, engine.source, grants, mode, 0, 50, cells)
    )


def test_explain_exact_price_count(tmp_path):
    """Retain a negative counting input and distinguish duplicate references to a quote.

    :param tmp_path: Settlement ledger.
    :returns: None.
    """
    price = TaskDependency(QUOTES)
    fallback = TaskDependency(SPARE)
    first = DependencyGroup(DependencyRule.ANY, (price, fallback))
    exact = DependencyGroup(DependencyRule.EXACTLY_N, (first, price, fallback), n=2)
    with ServiceRuntime(tmp_path / "settlement.db") as engine:
        engine.commit_inputs(
            CUTOFF,
            CASH_WORKER,
            TaskSpec(QUOTES),
            TaskSpec(SPARE, initial_state=TaskState.PAUSED),
            TaskSpec(NAV, exact),
            TaskSpec(REPORT, TaskDependency(NAV)),
        )
        source = engine.tasks[QUOTES].active_id
        nav = engine.tasks[NAV].active_id
        engine.commit_inputs(CUTOFF, ExecutionStarted(source), ExecutionFinished(source, 0))
        assert read_trace(engine, nav)["frame"] is None
        waiting = read_trace(engine, nav, "current")["conditions"]
        assert waiting[0]["verdict"] == "WAITING" and waiting[0]["matched_count"] == 2
        assert waiting[1]["matched"] and not waiting[1]["settled"]
        engine.commit_inputs(CUTOFF + MINUTE, TaskControl(SPARE, "cancel"))
        result = read_trace(engine, nav)
        rows = result["conditions"]
        assert [r["used"] for r in rows] == [True, True, True, False, True, True]
        assert rows[-1]["reason"] == "unmatched" and rows[-1]["state"] == "Cancelled"
        assert rows[2]["execution_id"] == rows[4]["execution_id"] == source
        assert len(result["items"][0]["parents"]) == 2
        assert all(edge["used"] for edge in result["items"][0]["parents"])
        assert engine.overview.history.consumers[source] == [nav]
        engine.commit_inputs(CUTOFF + MINUTE, ExecutionStarted(nav), ExecutionFinished(nav, 0))
        report = engine.tasks[REPORT].active_id
        assert {row["execution_id"] for row in read_trace(engine, report)["items"]} == {
            report,
            nav,
            source,
            engine.tasks[SPARE].result_id,
        }
        assert len(read_trace(engine, source)["items"]) == 3
        assert read_trace(engine, source, cells=1)["truncated"]
        engine.commit_inputs(CUTOFF + MINUTE, TaskControl(QUOTES, "abolish"))
        assert read_trace(engine, nav)["conditions"][2]["corrected_state"] == "Abolished"


def test_explain_manual_nav(tmp_path):
    """Record both successful quotes and a bypass without forging alternate evidence.

    :param tmp_path: Private rerun database.
    :returns: None.
    """
    first = DependencyGroup(DependencyRule.ANY, (TaskDependency(QUOTES), TaskDependency(SPARE)))
    with ServiceRuntime(tmp_path / "rerun.db") as engine:
        engine.commit_inputs(
            CUTOFF, replace(CASH_WORKER, capacity=2), TaskSpec(QUOTES), TaskSpec(SPARE)
        )
        for key in (QUOTES, SPARE):
            eid = engine.tasks[key].active_id
            engine.commit_inputs(CUTOFF, ExecutionStarted(eid), ExecutionFinished(eid, 0))
        engine.commit_inputs(CUTOFF, TaskSpec(NAV, first))
        eid = engine.tasks[NAV].active_id
        engine.commit_inputs(CUTOFF, ExecutionStarted(eid), ExecutionFinished(eid, 0))
        engine.commit_inputs(CUTOFF, TaskControl(NAV, "force_rerun"))
        fresh = engine.tasks[NAV].active_id
        original = read_trace(engine, eid)
        assert original["latest_id"] == fresh
        assert [r["used"] for r in original["conditions"]] == [True, True, False]
        assert all(r["matched"] for r in original["conditions"])
        forced = read_trace(engine, fresh)
        assert forced["bypassed"] and all(not r["used"] for r in forced["conditions"])
        assert not engine.executions[fresh].inputs
        with pytest.raises(ProtocolError, match="execution_changed"):
            read_trace(engine, eid, "current")
        with pytest.raises(ProtocolError, match="unknown_execution"):
            read_trace(engine, fresh, folders=())


def test_mask_custodian_evidence(tmp_path):
    """Do not expose a custodian's execution identity through the valuation graph.

    :param tmp_path: Isolated database with analyst grants only for the fund.
    :returns: None.
    """
    batch = SeedBatch(
        1,
        "fund",
        NAV.as_of_date,
        "desk",
        "nav",
        "uk",
        (),
        (TaskSpec(NAV, TaskDependency(QUOTES), task_id="nav", argv=("value",)),),
        scope=("", "fund"),
    )
    with ServiceRuntime(tmp_path / "scope.db") as engine:
        engine.commit_inputs(CUTOFF, CASH_WORKER, TaskSpec(QUOTES))
        eid = engine.tasks[QUOTES].active_id
        engine.commit_inputs(CUTOFF, ExecutionStarted(eid), ExecutionFinished(eid, 0))
        engine.commit_inputs(CUTOFF, batch)
        nav = engine.tasks[NAV].active_id
        hidden = read_trace(engine, nav, folders=("fund",))
        assert hidden["restricted"] and hidden["total"] == 0
        assert hidden["items"][1]["masked"] and hidden["items"][1]["execution_id"] is None
        assert hidden["items"][0]["parents"][0]["offset"] is None
        assert read_trace(engine, nav)["total"] == 1
        reader = RuntimeAccess(
            RuntimeViews(WorkerSessions(engine), [CASH_WORKER.name]),
            json.dumps(
                dict(task_view=[""], read_formal=["fund"], task_execute=[], read_temporary=[])
            ),
        )
        for detail in (reader.read_attempt(nav), reader.read_task(engine.tasks[NAV])):
            assert not detail["inputs"] and detail["restricted"]
        assert reader.read_task(engine.tasks[NAV])["decision"] is None
        engine.commit_inputs(CUTOFF, ExecutionStarted(nav), ExecutionFinished(nav, 0))
        report = TaskSpec(REPORT, TaskDependency(NAV), task_id="audit", argv=("report",))
        engine.commit_inputs(CUTOFF, replace(batch, tasks=(report,)))
        outer = read_trace(engine, engine.tasks[REPORT].active_id, folders=("fund",))
        assert outer["restricted"] and not outer["conditions_restricted"]
        assert outer["conditions"][0]["used"] and outer["items"][1]["conditions_restricted"]
        with engine.operations.db as db:
            db.execute(
                "INSERT INTO temporary_owners VALUES(?,?,?)",
                (QUOTES.task_instance_id, QUOTES.as_of_date.isoformat(), "alice"),
            )
        private = read_trace(engine, nav, folders=("fund",))["items"]
        assert [node["key"] for node in private] == [NAV, REPORT]


def test_await_custodian_switch(tmp_path):
    """Publish using the second source while the first is being replaced.

    :param tmp_path: Real journal for a partially stopped revision.
    :returns: None.
    """
    with ServiceRuntime(tmp_path / "switch.db") as engine:
        first = TaskSpec(QUOTES, argv=("tomorrow",))
        engine.commit_inputs(CUTOFF, replace(CASH_WORKER, capacity=3), first, TaskSpec(SPARE))
        old = engine.tasks[QUOTES].active_id
        other = engine.tasks[SPARE].active_id
        engine.commit_inputs(
            CUTOFF, ExecutionStarted(old), ExecutionStarted(other), ExecutionFinished(other, 0)
        )
        engine.commit_inputs(CUTOFF, replace(first, argv=("confirmed",)), TaskSpec(REPORT))
        assert QUOTES in engine.switching
        sources = DependencyGroup(
            DependencyRule.ANY,
            (TaskDependency(QUOTES), TaskDependency(REPORT), TaskDependency(SPARE)),
        )
        engine.commit_inputs(CUTOFF, TaskSpec(NAV, sources))
        eid = engine.tasks[NAV].active_id
        trace = read_trace(engine, eid)
        assert [item["reason"] for item in trace["conditions"][1:]] == [
            "switching",
            "switching",
            "matched",
        ]
        assert trace["items"][1]["switching"] and trace["items"][1]["execution_id"] == old
        assert trace["items"][2]["switching"] and trace["items"][2]["execution_id"] is None
        assert [x.execution_id for x in engine.executions[eid].inputs] == [other]


def test_compare_intraday_observations(tmp_path):
    """Distinguish the same quote observed before and after its completion.

    :param tmp_path: Private journal for two consumers of the same execution.
    :returns: None.
    :raises AssertionError: Earlier observations hide later evidence or vice versa.
    """
    hedge = make_settlement_key("hedge")
    quote = TaskDependency(QUOTES)
    rule = DependencyGroup(DependencyRule.ANY, (quote, TaskDependency(SPARE)))
    both = DependencyGroup(DependencyRule.ALL, (TaskDependency(NAV), TaskDependency(hedge)))
    with ServiceRuntime(tmp_path / "diamond.db") as engine:
        engine.commit_inputs(
            CUTOFF,
            replace(CASH_WORKER, capacity=3),
            TaskSpec(QUOTES),
            TaskSpec(SPARE),
            TaskSpec(NAV, rule),
            TaskSpec(hedge, quote),
            TaskSpec(REPORT, both),
        )
        source, backup, nav, trade, report = [
            engine.tasks[key].active_id for key in (QUOTES, SPARE, NAV, hedge, REPORT)
        ]
        engine.commit_inputs(
            CUTOFF, ExecutionStarted(source), ExecutionStarted(backup), ExecutionFinished(backup, 0)
        )
        engine.commit_inputs(CUTOFF + MINUTE, ExecutionFinished(source, 0))
        engine.commit_inputs(
            CUTOFF + MINUTE * 2,
            ExecutionStarted(nav),
            ExecutionFinished(nav, 0),
            ExecutionStarted(trade),
            ExecutionFinished(trade, 0),
        )
        rows = {node["execution_id"]: node for node in read_trace(engine, report)["items"]}
        assert rows[source]["varied"]
        assert rows[nav]["parents"][0]["observed_state"] == "Running"
        assert not rows[nav]["parents"][0]["used"]
        assert rows[trade]["parents"][0]["observed_state"] == "Success"
        assert rows[trade]["parents"][0]["used"]


def test_page_large_book(tmp_path):
    """Accurately count 55 allocations of one quote while redacting unrelated consumers.

    :param tmp_path: Trade and pricing scopes within the same runtime.
    :returns: None.
    """
    quote = TaskDependency(QUOTES)
    sources = DependencyGroup(DependencyRule.AT_LEAST_N, (quote,) * 55, n=52)
    desk = SeedBatch(
        1,
        "prices",
        QUOTES.as_of_date,
        "market",
        "quotes",
        "uk",
        (),
        (TaskSpec(QUOTES, task_id="source", argv=("quotes",)),),
        scope=("", "quotes"),
    )
    with ServiceRuntime(tmp_path / "portfolio.db") as engine:
        engine.commit_inputs(CUTOFF, CASH_WORKER, desk)
        source = engine.tasks[QUOTES].active_id
        engine.commit_inputs(CUTOFF, ExecutionStarted(source), ExecutionFinished(source, 0))
        engine.commit_inputs(CUTOFF, TaskSpec(NAV, sources))
        eid = engine.tasks[NAV].active_id
        result = read_trace(engine, eid)
        assert len(result["conditions"]) == 50 and result["total"] == 56
        assert result["conditions"][0]["matched_count"] == 55
        assert len(read_trace(engine, source, folders=("quotes",))["items"]) == 1
        view = RuntimeViews(WorkerSessions(engine), [CASH_WORKER.name])
        grants = json.dumps(dict(task_view=[""], read_formal=[""], read_temporary=[]))
        tail = asyncio.run(
            DispatchQueries(view).read_dispatch(eid, engine.source, grants, "dispatch", 50, 50, 600)
        )
        assert [r["used"] for r in tail["conditions"]] == [True] * 3 + [False] * 3
        assert result["items"][0]["parents"][0]["offset"] == 1
