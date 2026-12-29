"""Check version evidence and command limits through the desk and Scheduler."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime

from management_examples import open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_contracts.historical_seeds import HistoricalWindow
from seedrail_contracts.task_definitions import TaskState
from seedrail_scheduler.domain.execution_records import ExecutionFinished
from seedrail_scheduler.store.service_runtime import ServiceRuntime


async def exercise_override(wire, engine, host):
    """Rerun a skipped feed after a repair without repeating the failed command.

    :param wire: Private service network.
    :param engine: Scheduler for this pricing desk.
    :param host: Test Worker.
    :returns: None.
    :raises AssertionError: The original template, evidence or retry policy changed.
    """
    async with open_monitor(wire) as desk:
        batch = make_seed(wire.root)
        source = replace(batch.tasks[0], retries=4, skip_when=True, initial_state=TaskState.PAUSED)
        inputs = (("account", 9007199254740993), ("tick", -0.0), ("name", "UK"))
        engine.submit_batch("quotes", replace(batch, tasks=(source,), parameters=inputs))
        key = dict(task_instance_id="quotes", as_of_date="2026-02-06")
        run = dict(key=key, expected_version=0, request_id="fix", action="force_rerun", priority=0)
        first = (await desk.post("operations", json=run)).json()
        assert first["version"] == 1 and first["execution_id"] == 2
        assert first["previous_priority"] == 3000 and first["priority"] == 0
        assert first["remaining_retries"] == 0
        assert engine.executions[2].worker == "market"
        engine.commit_inputs(datetime.now(UTC), ExecutionFinished(2, error="Worker exited."))
        assert engine.executions[2].state == "Error" and engine.get_next_time() is None
        assert (await desk.post("operations", json=run)).json()["execution_id"] == 2
        assert len(engine.executions) == 2
        history = (await desk.get("executions", params=key)).json()["items"]
        original, adjusted = history
        assert adjusted["definition"]["submission"] is None
        assert adjusted["parameter_literals"] == {"account": "9007199254740993", "tick": "-0.0"}
        assert original["definition"]["priority"] == 3000
        assert adjusted["version_origin"] == "priority"
        assert adjusted["version_created_at"] and adjusted["definition"]["priority"] == 0
        assert adjusted["definition"]["retries"] == 4
        assert adjusted["definition"]["registered_priority"] == 3000
        assert engine.executions[1].state == TaskState.SKIPPED
        assert engine.tasks[source.key].state == TaskState.ERROR
        assert engine.tasks[source.key].get_registered_spec() == source


def test_record_price_override(tmp_path):
    """Restore the same manual revision after the service restarts.

    :param tmp_path: Isolated service directory.
    :returns: None.
    :raises AssertionError: Replay creates a retry or loses the priority change.
    """
    asyncio.run(run_scenario(tmp_path, exercise_override))
    with ServiceRuntime(tmp_path / "scheduler.sqlite") as desk:
        key = make_seed(tmp_path).tasks[0].key
        assert desk.tasks[key].spec.priority == 0 and len(desk.versions[key]) == 2
        assert desk.tasks[key].state == TaskState.ERROR
        assert desk.tasks[key].get_registered_spec().priority == 3000
        assert desk.get_next_time() is None


async def exercise_backfill(wire, engine, host):
    """Compare a historical replacement against its original registration.

    :param wire: Private service network.
    :param engine: Running Scheduler.
    :param host: Local Worker.
    :returns: None.
    :raises AssertionError: A historical replacement looks like an ordinary Seed.
    """
    async with open_monitor(wire) as desk:
        feed = make_seed(wire.root)
        batch = replace(feed, tasks=(replace(feed.tasks[0], skip_when=True),))
        engine.submit_batch("quotes", batch)
        key = dict(task_instance_id="quotes", as_of_date="2026-02-06")
        engine.commit_inputs(datetime.now(UTC), HistoricalWindow((batch,)))
        initial, revised = (await desk.get("executions", params=key)).json()["items"]
        assert initial["version_origin"] == "seed" and revised["version_origin"] == "history"
        assert revised["version"] == 1 and revised["version_created_at"]


def test_distinguish_historical_origin(tmp_path):
    """Expose an explicitly replaced version even for equal historical inputs.

    :param tmp_path: Test-owned journal folder.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_backfill))


async def exercise_one_off(wire, engine, host):
    """Keep an analyst's ad hoc command private while comparing two priorities.

    :param wire: Local service transport.
    :param engine: Scheduler serving the analyst.
    :param host: Local Worker.
    :returns: None.
    :raises AssertionError: An authorization bypass or command disclosure occurred.
    """
    async with open_monitor(wire) as desk:
        body = dict(as_of_date="2026-02-06", argv=["check.exe", "trade-id"], initial_state="Paused")
        path = "temporary-tasks"
        preview = (await desk.post(path + "/preview", json=body)).json()
        assert preview["definition"]["priority"] == 2000
        request = dict(preview_id=preview["preview_id"], request_id="check")
        key = (await desk.post(path, json=request)).json()["key"]
        run = dict(key=key, expected_version=0, action="mark_as_ready", request_id="expedite")
        assert (await desk.post("operations", json=run | dict(priority=8001))).status_code == 422
        assert (await desk.post("operations", json=run | dict(priority=8000))).json()[
            "version"
        ] == 1
        response = await desk.get("executions", params=key)
        assert "trade-id" not in response.text and "check.exe" not in response.text
        assert [i["priority_summary"]["priority"] for i in response.json()["items"]] == [2000, 8000]
        assert len(engine.executions) == 2


def test_limit_manual_commands(tmp_path):
    """Apply the one-off limits on priority changes as well as on preview.

    :param tmp_path: Test-owned command journals.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_one_off))
