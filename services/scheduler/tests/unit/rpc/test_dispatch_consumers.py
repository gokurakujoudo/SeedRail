"""Read each consumer's original observation from the upstream execution."""

import asyncio
import json
from pathlib import Path

from scenarios.cash_scenario import CUTOFF, MINUTE
from scenarios.settlement_scenario import LOCAL_WORKER, make_settlement_key
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    DependencyRule,
    TaskDependency,
    TaskSpec,
)
from seedrail_scheduler.domain.execution_records import (
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
)
from seedrail_scheduler.rpc.dispatch_queries import DispatchQueries
from seedrail_scheduler.rpc.runtime_views import RuntimeViews
from seedrail_scheduler.rpc.worker_sessions import WorkerSessions
from seedrail_scheduler.store.service_runtime import ServiceRuntime


def read_consumers(engine, origin, cells=600):
    """Read the original release graph from the desk.

    :param engine: Isolated book of settlements.
    :param origin: Upstream execution to review.
    :param cells: Maximum number of visible executions.
    :returns: Public dispatch facts.
    """
    view = RuntimeViews(WorkerSessions(engine), [LOCAL_WORKER.name])
    grants = json.dumps(dict(task_view=[""], read_formal=[""], read_temporary=[]))
    return asyncio.run(
        DispatchQueries(view).read_dispatch(origin, engine.source, grants, "dispatch", 0, 50, cells)
    )


def test_trace_consumer_corrections(tmp_path: Path) -> None:
    """Follow a withdrawn quote and valuation through two levels of consumers.

    :param tmp_path: Journal that the Scheduler reopens after both withdrawals.
    :returns: None.
    """
    quote, nav, report, recall, amend = map(
        make_settlement_key, ("quote", "valuation", "report", "recall", "amend")
    )
    path = tmp_path / "book.db"
    with ServiceRuntime(path) as engine:
        engine.commit_inputs(
            CUTOFF,
            LOCAL_WORKER,
            TaskSpec(quote),
            TaskSpec(nav, TaskDependency(quote)),
            TaskSpec(report, TaskDependency(nav)),
            TaskSpec(recall, TaskDependency(quote, "Abolished")),
            TaskSpec(amend, TaskDependency(nav, "Abolished")),
        )
        source, valuation = engine.tasks[quote].active_id, engine.tasks[nav].active_id
        engine.commit_inputs(CUTOFF, ExecutionStarted(source), ExecutionFinished(source, 0))
        engine.commit_inputs(CUTOFF, ExecutionStarted(valuation), ExecutionFinished(valuation, 0))
        engine.commit_inputs(
            CUTOFF + MINUTE, TaskControl(quote, "abolish"), TaskControl(nav, "abolish")
        )
        original = read_consumers(engine, source)
        rows = {row["key"]: row for row in original["items"]}
        for key in (quote, nav):
            assert rows[key]["state"] == "Abolished" and rows[key]["varied"]
        for child, parent, observed in (
            (nav, source, "Success"),
            (report, valuation, "Success"),
            (recall, source, "Abolished"),
            (amend, valuation, "Abolished"),
        ):
            (edge,) = rows[child]["parents"]
            assert edge["execution_id"] == parent and edge["used"]
            assert edge["observed_state"] == observed and not edge["switching"]
        partial = read_consumers(engine, source, cells=2)
        origin, first = partial["items"]
        assert partial["truncated"] and not origin.get("varied")
        assert origin["state"] == "Abolished"
        assert first["parents"][0]["observed_state"] == "Success"
    with ServiceRuntime(path) as restored:
        assert read_consumers(restored, source)["items"] == original["items"]


def test_trace_consumer_at_node_limit(tmp_path: Path) -> None:
    """Keep both inputs of a visible report when an earlier consumer exceeds the limit.

    :param tmp_path: Private journal of the pricing desk.
    :returns: None.
    """
    feed, bonds, stocks, extra, report, calendar = map(
        make_settlement_key, ("feed", "bonds", "stocks", "extra", "report", "calendar")
    )
    prices = DependencyGroup(
        DependencyRule.ALL, tuple(TaskDependency(key) for key in (bonds, stocks, stocks, calendar))
    )
    with ServiceRuntime(tmp_path / "holdings.db") as engine:
        engine.commit_inputs(
            CUTOFF,
            LOCAL_WORKER,
            TaskSpec(feed),
            TaskSpec(bonds, TaskDependency(feed)),
            TaskSpec(stocks, TaskDependency(feed)),
            TaskSpec(extra, TaskDependency(stocks)),
            TaskSpec(report, prices),
            TaskSpec(calendar, skip_when=True),
        )
        for key in (feed, stocks, bonds):
            eid = engine.tasks[key].active_id
            engine.commit_inputs(CUTOFF, ExecutionStarted(eid), ExecutionFinished(eid, 0))
        source = engine.tasks[feed].result_id
        page = read_consumers(engine, source, cells=4)
        rows = {row["key"]: row for row in page["items"]}
        assert page["truncated"] and set(rows) == {feed, bonds, stocks, report}
        assert [edge["key"] for edge in rows[report]["parents"]] == [bonds, stocks]
        assert not rows[feed].get("varied")
        full = read_consumers(engine, source)
        assert not full["truncated"]
        complete = {row["key"]: row for row in full["items"]}
        assert set(complete) == {*rows, extra}
        assert complete[report]["parents"] == rows[report]["parents"]


def test_optional_backup_quote(tmp_path: Path) -> None:
    """Keep a missing provider visible when the desk requires zero backup quotes.

    :param tmp_path: Scheduler history for the close.
    :returns: None after replaying both the release and the late provider registration.
    """
    backup, report = map(make_settlement_key, ("backup", "report"))
    optional = DependencyGroup(DependencyRule.AT_LEAST_N, (TaskDependency(backup),), n=0)
    path = tmp_path / "optional.db"
    with ServiceRuntime(path) as engine:
        engine.commit_inputs(CUTOFF, LOCAL_WORKER, TaskSpec(report, optional))
        eid = engine.tasks[report].active_id
        assert engine.executions[eid].worker and not engine.executions[eid].inputs
        engine.commit_inputs(CUTOFF + MINUTE, TaskSpec(backup, skip_when=True))
    with ServiceRuntime(path) as restored:
        page = read_consumers(restored, eid)
        group, candidate = page["conditions"]
        assert group["matched"] and group["used"] and group["n"] == 0
        assert candidate["key"] == backup and candidate["reason"] == "missing"
        assert candidate["execution_id"] is None and not candidate["used"]
        assert page["items"][0]["parents"][0]["used"] is False
