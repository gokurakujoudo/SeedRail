"""Inject journal faults at operator commit boundaries."""

import asyncio
import sqlite3
from unittest.mock import patch

from management_examples import open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario


async def exercise_commits(wire, engine, host):
    """Rollback the control if the associated durable receipt cannot commit.

    :param wire: Local RPC hosts.
    :param engine: Scheduler journal.
    :param host: Pricing Worker.
    :returns: None.
    """
    async with open_monitor(wire) as desk:
        engine.submit_batch("values", make_seed(wire.root, 9))
        key = dict(task_instance_id="valuation", as_of_date="2026-02-09")
        item = dict(key=key, action="pause", request_id="pause-1", expected_version=0)
        revision = engine.read_revision()
        with patch.object(
            desk.service.store, "record_action", side_effect=sqlite3.OperationalError("audit full")
        ):
            assert (await desk.post("operations", json=item)).status_code == 503
        assert engine.read_revision() == revision
        assert not desk.service.db.execute("SELECT * FROM requests").fetchall()
        with patch.object(
            engine.operations, "save_receipt", side_effect=sqlite3.OperationalError("disk full")
        ):
            assert (await desk.post("operations", json=item)).json()["status"] == "pending_lookup"
        assert engine.read_revision() == revision and engine.executions[1].state == "WaitDependency"
        assert (await desk.post("operations", json=item | dict(reconfirm=True))).json()[
            "state"
        ] == "Paused"
        release = item | dict(action="mark_as_ready", request_id="release-1")
        with patch.object(
            desk.service.store,
            "save_decision",
            side_effect=sqlite3.OperationalError("storage full"),
        ):
            assert (await desk.post("operations", json=release)).status_code == 503
        assert engine.executions[1].state == "Ready"
        revision = engine.read_revision()
        assert (await desk.post("operations", json=release)).json()["execution_id"] == 1
        assert engine.read_revision() == revision
        assert (
            len((await desk.get("audit?request_id=release-1&execution_id=1")).json()["items"]) == 1
        )
        bad = item | dict(request_id="invalid", action="resume")
        assert (await desk.post("operations", json=bad)).json()["status"] == "rejected"


def test_control_rollback(tmp_path):
    """Only committed controls may change the effective state.

    :param tmp_path: Temporary service roots.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_commits))


async def exercise_retry(wire, engine, host):
    """Cancel a pending automatic retry without binding the action to its predecessor.

    :param wire: In-process service transport.
    :param engine: Scheduler for the exchange.
    :param host: Single pricing Worker.
    :returns: None.
    """
    from dataclasses import replace
    from datetime import UTC, datetime, timedelta

    from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted

    async with open_monitor(wire) as desk:
        batch = make_seed(wire.root)
        prices = replace(batch.tasks[0], retries=1, retry_delay=timedelta(minutes=5))
        engine.submit_batch("quotes", replace(batch, tasks=(prices,)))
        original = (await desk.get("instances")).json()["items"][0]
        assert original["active_id"] == 1
        engine.commit_inputs(
            datetime.now(UTC), ExecutionStarted(1), ExecutionFinished(1, exit_code=2)
        )
        pending = (await desk.get("instances")).json()["items"][0]
        assert pending["reason"] == "retry_at" and pending["active_id"] == 2
        cancel = dict(
            request_id="cancel-retry",
            action="cancel",
            key=original["key"],
            expected_version=original["version"],
        )
        answer = (await desk.post("operations", json=cancel)).json()
        assert answer["execution_id"] == 2 and answer["state"] == "Cancelled"
        assert (await desk.get("executions/1")).json()["state"] == "Failure"
        assert (await desk.get("executions/2")).json()["state"] == "Cancelled"


def test_cancel_retry(tmp_path):
    """Use the displayed version while acting on the current execution.

    :param tmp_path: Private quote data.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_retry))
