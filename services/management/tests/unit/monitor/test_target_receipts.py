"""Check concurrent desk decisions against a Friday quote and its automatic retries."""

import asyncio
from pathlib import Path
from unittest.mock import patch

from management_examples import issue_header, open_monitor
from rpc_scenarios import WireFaults, run_scenario
from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted
from seedrail_scheduler.store.service_runtime import ServiceRuntime
from seedrail_worker.local_worker import LocalWorker
from target_examples import KEY, LIMITS, MINUTE, OPEN, QUOTE, bind_action, read_quote, stage_quotes


async def race_operators(wire: WireFaults, engine: ServiceRuntime, host: LocalWorker) -> None:
    """Reject a delayed release, then reject a second forced run after Bob's success.

    :param wire: Authenticated service transport.
    :param engine: One durable journal shared by two callers.
    :param host: Worker whose slot is checked at each turn.
    :returns: None.
    :raises AssertionError: The old page triggers a later execution or corrupts a receipt.
    """
    stage_quotes(engine)
    async with open_monitor(wire) as desk:
        with patch("seedrail_scheduler.rpc.management_routes.datetime") as clock:
            clock.now.return_value = OPEN + 2 * MINUTE
            waiting = await read_quote(desk)
            early = bind_action(waiting, "mark_as_ready", "release")
            assert waiting["state"] == "WaitTime" and waiting["latest_id"] == 42
            sent = await desk.post("operations", headers=desk.other, json=early)
            released = sent.raise_for_status().json()
            assert released["execution_id"] == 42 and released["remaining_retries"] == 1
            assert [run.execution_id for run in engine.list_bindings(host.name)] == [42]
            engine.commit_inputs(OPEN + 3 * MINUTE, ExecutionStarted(42), ExecutionFinished(42, 2))
            clock.now.return_value = OPEN + 4 * MINUTE
            stale = (await desk.post("operations", json=early)).raise_for_status().json()
            assert stale["status"] == "rejected" and "Execution 43" in stale["reason"]
            assert stale["execution_id"] is None and not engine.list_bindings(host.name)
            assert engine.tasks[QUOTE].retry_at == OPEN + 8 * MINUTE
            assert engine.executions[43].state == "WaitTime"
            assert engine.executions[43].manual_action is None

            engine.commit_inputs(OPEN + 9 * MINUTE, ExecutionStarted(43), ExecutionFinished(43, 2))
            closed = await read_quote(desk)
            assert closed["active_id"] is None and closed["latest_id"] == 43
            force = bind_action(closed, "force_rerun", "retry-final")
            clock.now.return_value = OPEN + 12 * MINUTE
            winner = (await desk.post("operations", headers=desk.other, json=force)).json()
            assert winner["execution_id"] == 44 and winner["remaining_retries"] == 0
            engine.commit_inputs(OPEN + 12 * MINUTE, ExecutionStarted(44), ExecutionFinished(44, 0))
            clock.now.return_value = OPEN + 13 * MINUTE
            denied = (await desk.post("operations", json=force)).raise_for_status().json()
            assert denied["status"] == "rejected" and "Execution 44" in denied["reason"]
            assert denied["state"] == "Success" and denied["execution_id"] is None
            revision = engine.read_revision()
            assert (await desk.post("operations", json=force)).json() == denied
            conflict = await desk.post("operations", json=dict(force, expected_execution_id=44))
            assert conflict.json()["code"] == "operation_conflict"
            own = (await desk.get("operations/retry-final")).json()
            other = (await desk.get("operations/retry-final", headers=desk.other)).json()
            assert own["status"] == "rejected" and own["execution"] is None
            assert other["status"] == "accepted" and other["execution"]["execution_id"] == 44
            assert engine.read_revision() == revision and not engine.list_bindings(host.name)
            assert engine.tasks[QUOTE].manual_revision == 2


def test_concurrent_controls(tmp_path: Path) -> None:
    """Replay the two operators' decisions without creating execution 45.

    :param tmp_path: A private database and service credentials.
    :returns: None.
    :raises AssertionError: A rejected action survives as a new execution after restart.
    """
    with patch("seedrail_scheduler.rpc.worker_sessions.datetime") as clock:
        clock.now.return_value = OPEN - MINUTE
        asyncio.run(run_scenario(tmp_path, race_operators))
    with ServiceRuntime(tmp_path / "scheduler.sqlite") as restored:
        assert restored.tasks[QUOTE].attempts == [41, 42, 43, 44]
        assert restored.executions[44].outcome == "Success"
        assert restored.tasks[QUOTE].active_id is None and len(restored.executions) == 44


async def compare_allowances(wire: WireFaults, engine: ServiceRuntime, host: LocalWorker) -> None:
    """Separate normal, remaining, forced and unavailable retries without advancing the clock.

    :param wire: Management transport.
    :param engine: Isolated order journal.
    :param host: Local pricing Worker.
    :returns: None.
    :raises AssertionError: A read advances scheduling or reveals protected fields.
    """
    stage_quotes(engine)
    async with open_monitor(wire) as desk:
        auditor = issue_header(desk.service.store, "observer", ["audit"])
        revision = engine.read_revision()
        for headers in (auditor, desk.viewer):
            row = (await desk.get("instances/detail", params=KEY, headers=headers)).json()
            assert row["key"] == KEY and not row["actions"] and LIMITS.isdisjoint(row)
        listing = (await desk.get("instances")).json()
        assert len(listing["items"]) == 38 and all(LIMITS.isdisjoint(t) for t in listing["items"])
        waiting = await read_quote(desk)
        assert waiting["normal_retries"] == 2 and waiting["remaining_retries"] == 1
        assert waiting["registered_deadline"] == waiting["deadline"]
        assert waiting["can_recover"] and engine.read_revision() == revision
        with patch("seedrail_scheduler.rpc.management_routes.datetime") as clock:
            clock.now.return_value = OPEN + MINUTE
            cancel = dict(key=KEY, expected_version=3, request_id="cancel", action="cancel")
            result = (await desk.post("operations", json=cancel)).json()
            assert result["execution_id"] == 42 and result["state"] == "Cancelled"
            closed = await read_quote(desk)
            assert closed["remaining_retries"] is None and closed["normal_retries"] == 2
            force = bind_action(closed, "force_rerun", "urgent")
            wire.drop.add("/v1/management/commands")
            pending = (await desk.post("operations", json=force)).raise_for_status().json()
            assert pending == {"request_id": "urgent", "status": "pending_lookup"}
            received = (await desk.get("operations/urgent")).raise_for_status().json()
            forced = await read_quote(desk)
            assert forced["active_id"] == received["execution_id"] == 43
            assert forced["remaining_retries"] == received["remaining_retries"] == 0
            assert forced["normal_retries"] == 2
            assert [item.execution_id for item in engine.list_bindings(host.name)] == [43]
            engine.commit_inputs(OPEN + 2 * MINUTE, ExecutionStarted(43), ExecutionFinished(43, 2))
            ended = await read_quote(desk)
            assert ended["state"] == "Failure" and ended["remaining_retries"] is None
            assert not engine.list_bindings(host.name) and len(engine.executions) == 43


async def revisit_result(wire: WireFaults, engine: ServiceRuntime, host: LocalWorker) -> None:
    """Detect an older correction even when the state has returned to its original value.

    :param wire: Authenticated local applications.
    :param engine: Quote service holding all attempts.
    :param host: Worker whose slot was released by the failed trade.
    :returns: None.
    :raises AssertionError: A stale decision takes effect or erases an earlier result.
    """
    stage_quotes(engine)
    async with open_monitor(wire) as desk:
        with patch("seedrail_scheduler.rpc.management_routes.datetime") as clock:
            clock.now.return_value = OPEN + MINUTE
            original = await read_quote(desk)
            waiting = bind_action(original, "mark_as_ready", "old-release")
            pause = dict(key=KEY, action="pause", expected_version=3, request_id="hold")
            paused = (await desk.post("operations", headers=desk.other, json=pause)).json()
            assert paused["state"] == "Paused"
            denied = (await desk.post("operations", json=waiting)).json()
            assert denied["status"] == "rejected" and "Execution 42" in denied["reason"]

            first: dict[str, object] = {}
            for number, action in enumerate(("mark_as_success", "abolish", "mark_as_success")):
                current = await read_quote(desk)
                order = bind_action(current, action, f"check-{number}")
                order["reason"] = "Rechecked against the exchange settlement file."
                result = await desk.post("operations", headers=desk.other, json=order)
                assert result.raise_for_status().json()["status"] == "accepted"
                if number == 0:
                    first = await read_quote(desk)
                    assert first["correction_count"] == 1
            latest = await read_quote(desk)
            assert latest["state"] == first["state"] == "ManuallySucceeded"
            assert latest["latest_id"] == first["latest_id"] == 42
            assert latest["correction_count"] == 3
            for action in ("force_rerun", "abolish"):
                stale = bind_action(first, action, "outdated-" + action)
                refusal = (await desk.post("operations", json=stale)).json()
                assert refusal["status"] == "rejected" and "3 corrections" in refusal["reason"]
            assert engine.tasks[QUOTE].attempts == [41, 42] and not engine.list_bindings(host.name)
            assert engine.executions[41].outcome == "Failure"
            assert (
                engine.executions[42].outcome is None
                and len(engine.executions[42].corrections) == 3
            )


def test_stale_correction(tmp_path: Path) -> None:
    """Separate an outdated state from an outdated correction count.

    :param tmp_path: Journal containing the failed opening quote.
    :returns: None.
    """
    with patch("seedrail_scheduler.rpc.worker_sessions.datetime") as clock:
        clock.now.return_value = OPEN - MINUTE
        asyncio.run(run_scenario(tmp_path, revisit_result))


def test_visible_allowances(tmp_path: Path) -> None:
    """Inspect the limits for one attempt through the Management API.

    :param tmp_path: Test-owned role settings, credentials and runtime.
    :returns: None.
    """
    with patch("seedrail_scheduler.rpc.worker_sessions.datetime") as clock:
        clock.now.return_value = OPEN - MINUTE
        asyncio.run(run_scenario(tmp_path, compare_allowances))
