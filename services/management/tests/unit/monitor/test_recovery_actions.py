"""Exercise confirmations on a desk where a missed quote blocks later calculations."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from management_examples import open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_contracts.task_definitions import TaskState
from seedrail_management.management_command import parse_grants
from seedrail_scheduler.store.service_runtime import ServiceRuntime


async def settle_deferred(wire, engine, host):
    """Recover a cross-weekend chain and keep a Monday human hold.

    :param wire: Loopback services and credentials.
    :param engine: Original journal.
    :param host: Worker owning the authenticated lease.
    :returns: None.
    :raises AssertionError: The preview writes data, repeats, or bypasses a permission.
    """
    now = datetime.now(UTC)
    friday = make_seed(wire.root)
    quotes = replace(friday.tasks[0], deadline=now - timedelta(minutes=12))
    monday = make_seed(wire.root, 9)
    engine.commit_inputs(now, replace(friday, tasks=(quotes,)), monday)
    assert engine.tasks[quotes.key].state == TaskState.OVERDUE
    valuation = engine.tasks[monday.tasks[0].key]
    assert valuation.state == TaskState.WAIT_DEPENDENCY
    query = {"key": dict(task_instance_id="quotes", as_of_date="2026-02-06")}
    async with open_monitor(wire) as desk:
        assert (
            await desk.post("cascades/preview", json=query, headers=desk.viewer)
        ).status_code == 403
        plan = (await desk.post("cascades/preview", json=query)).json()
        first, second = plan["items"]
        assert first["action"] == "new" and second["parents"] == [first["id"]]
        assert second["action"] == "reuse" and second["required"]
        assert not second["actual"] and not engine.cascades
        command = dict(
            query,
            token=plan["token"],
            request_id="portfolio-UK",
            minutes=45,
            # Submission order need not follow business dates.
            items=[dict(id=r["id"], paused=r == second, extend=True) for r in (second, first)],
        )
        for invalid, code in [
            (dict(command, token="stale"), "stale_recovery"),
            (dict(command, request_id=None), "missing_request_id"),
            (dict(command, items=[]), "invalid_selection"),
            (dict(command, items=command["items"][:1]), "unselected_parent"),
            (dict(command, minutes=None), "missing_deadline"),
            (dict(command, target=now.isoformat()), "ambiguous_deadline"),
            (dict(command, minutes=10**16), "invalid_deadline"),
            (dict(command, minutes=1), "deadline_passed"),
        ]:
            error = await desk.post("cascades/run", json=invalid)
            assert error.json()["code"] == code
        assert not engine.cascades
        response = await desk.post("cascades/run", json=command)
        saved = response.json()
        assert saved["status"] == "applied"
        assert (await desk.post("cascades/run", json=command)).json() == saved
        assert (await desk.post("cascades/run", json=dict(command, minutes=90))).json()[
            "code"
        ] == "request_conflict"
        assert len(engine.executions) == 3
        assert valuation.active_id == second["id"] and valuation.state == TaskState.PAUSED
        assert engine.make_order(engine.executions[3]).deadline == now + timedelta(minutes=33)
        assert (await desk.get("cascades")).json()["items"] == [saved]
        assert not (await desk.get("cascades", headers=desk.other)).json()["items"]
        row = (await desk.get("operations?as_of_date=2026-02-09&q=quotes")).json()["items"][0]
        assert row["kind"] == "cascade" and row["end_day"] == "2026-02-09"
        assert row["source"] == engine.source and row["items"][0]["choice"] == "reuse"
        assert row["key"] == query["key"]
        wire.drop.add("/v1/management/cascades")
        assert (await desk.get("operations")).json()["partial"]
        wire.after = lambda: desk.service.sessions.replace_grants(
            parse_grants("alice", "task_view")
        )
        assert (await desk.post("cascades/preview", json=query)).status_code == 403


def test_recover_portfolio(tmp_path):
    """Restore the confirmation and its selected attempts from the committed journal.

    :param tmp_path: Isolated service workspace.
    :returns: None.
    :raises AssertionError: Reopening the database chooses another attempt.
    """
    asyncio.run(run_scenario(tmp_path, settle_deferred))
    with ServiceRuntime(tmp_path / "scheduler.sqlite") as recovered:
        row = recovered.cascades["alice", "portfolio-UK"]
        assert row.status == "applied" and len(row.results) == 2
        assert recovered.executions[3].deadline_override is not None


def test_revoke_after_confirmation(tmp_path):
    """Keep one accepted stop valid after a shift handoff without retaining read access.

    :param tmp_path: Private request journal.
    :returns: None.
    :raises AssertionError: A revoked principal sees outcomes or prevents a confirmed replacement.
    """
    from seedrail_contracts.worker_dispatch import ExecutionReport
    from seedrail_scheduler.domain.worker_events import ExecutionStarted, WorkerUpdate

    async def change_desk(wire, engine, host):
        """Revoke a grant while a pricing process is still draining.

        :param wire: Isolated RPC channels.
        :param engine: Durable Scheduler state.
        :param host: Registered pricing Worker.
        :returns: None.
        :raises AssertionError: The former operator can submit or read the authorized batch.
        """
        now = datetime.now(UTC)
        market = make_seed(wire.root)
        engine.commit_inputs(now, market)
        key = market.tasks[0].key
        task = engine.tasks[key]
        eid = task.active_id
        engine.commit_inputs(now, ExecutionStarted(eid))
        original = engine.executions[eid]
        query = dict(
            key=dict(task_instance_id=key.task_instance_id, as_of_date=str(key.as_of_date))
        )
        async with open_monitor(wire) as desk:
            plan = (await desk.post("cascades/preview", json=query)).json()
            confirm = dict(
                query,
                request_id="shift-end",
                token=plan["token"],
                items=[dict(id=eid, paused=True, extend=False)],
            )
            saved = (await desk.post("cascades/run", json=confirm)).json()
            assert saved["status"] == "waiting" and saved["items"][0]["choice"] == "interrupt"
            desk.service.sessions.replace_grants(parse_grants("alice", "task_execute@other"))
            assert (await desk.get("operations")).json()["total"] == 0
            assert (await desk.post("cascades/preview", json=query)).status_code == 403
            assert (await desk.get("cascades")).json()["items"] == []
            assert (await desk.post("cascades/run", json=confirm)).status_code == 403
            report = ExecutionReport(
                source=engine.source,
                execution_id=eid,
                ticket="feed",
                accepted_at=now,
                started_at=now,
                reason="interrupt",
                finished_at=datetime.now(UTC),
            )
            engine.commit_inputs(
                datetime.now(UTC), WorkerUpdate(eid, original.worker, original.dispatch_seq, report)
            )
            assert engine.cascades["alice", "shift-end"].status == "applied"
            assert task.state == TaskState.PAUSED and task.active_id != eid
            assert (await desk.get("operations")).json()["items"] == []

    asyncio.run(run_scenario(tmp_path, change_desk))
