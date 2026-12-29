"""Exercise the single-root workflow through the existing cascade and control APIs."""

import asyncio
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import pytest
from management_examples import open_monitor
from rpc_scenarios import WireFaults, run_scenario
from seedrail_contracts.task_definitions import InstanceKey, TaskDependency, TaskSpec
from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted
from seedrail_scheduler.store.service_runtime import ServiceRuntime
from seedrail_worker.local_worker import LocalWorker
from target_examples import KEY, MINUTE, OPEN, QUOTE, bind_action, read_quote, stage_quotes

DAY = KEY["as_of_date"]
QUERY = dict(key=KEY, start=DAY, end=DAY)


@pytest.mark.parametrize(
    ("paused", "override", "old_state", "current", "allowance"),
    [
        (False, 8000, "Ready", 42, 1),
        (False, 3000, "Abolished", 43, 2),
        (False, 9000, "Abolished", 43, 2),
        (True, 9000, "Error", 43, 2),
    ],
)
def test_release_priority(
    tmp_path: Path, paused: bool, override: int, old_state: str, current: int, allowance: int
) -> None:
    """Compare a release against a temporary priority on the pending execution.

    :param tmp_path: Test-owned management and scheduler configuration.
    :param paused: Hold the existing retry during its recovery.
    :param override: Priority entered on the release confirmation.
    :param old_state: Expected state of the retained or superseded wait.
    :param current: Actual ID the release should dispatch.
    :param allowance: Automatic retries after the release.
    :returns: None.
    :raises AssertionError: The release compares against the template or resets the wrong round.
    """

    async def release_retry(wire: WireFaults, engine: ServiceRuntime, host: LocalWorker) -> None:
        """Extend just this retry, adjust its priority and release the observed task.

        :param wire: Authenticated service transport.
        :param engine: One exchange journal.
        :param host: The market node receiving the order.
        :returns: None.
        :raises AssertionError: A preview, priority change or receipt contradicts the journal.
        """
        stage_quotes(engine)
        async with open_monitor(wire) as desk:
            before = engine.tasks[QUOTE].manual_revision
            preview = (await desk.post("cascades/preview", json=QUERY)).raise_for_status().json()
            assert preview["roots"] == [42] and preview["items"][0]["action"] == "reuse"
            assert engine.tasks[QUOTE].manual_revision == before == 0
            assert not engine.cascades
            request = dict(
                QUERY,
                token=preview["token"],
                request_id="priority",
                items=[dict(id=42, paused=paused, extend=True)],
                priority=8000,
                minutes=30,
            )
            receipt = (await desk.post("cascades/run", json=request)).raise_for_status().json()
            assert receipt["status"] == "applied" and receipt["items"][0]["execution_id"] == 42
            assert engine.tasks[QUOTE].manual_revision == 1
            assert engine.tasks[QUOTE].retry_at == OPEN + 5 * MINUTE
            row = await read_quote(desk)
            assert row["priority"] == 8000 and row["remaining_retries"] == 1
            assert datetime.fromisoformat(str(row["registered_deadline"])) == OPEN + 30 * MINUTE
            assert datetime.fromisoformat(str(row["deadline"])) == OPEN + 60 * MINUTE
            command = bind_action(row, "mark_as_ready", "release")
            dispatch = await desk.post("operations", json=dict(command, priority=override))
            decision = dispatch.raise_for_status().json()
            assert (
                decision["execution_id"] == current and decision["remaining_retries"] == allowance
            )
            assert decision["previous_priority"] == 8000 and decision["priority"] == override
            assert decision["version"] == (3 if current == 42 else 4)
            assert decision["execution_number"] == (2 if current == 42 else 1)
            assert engine.executions[42].state == old_state
            assert [attempt.execution_id for attempt in engine.list_bindings(host.name)] == [
                current
            ]
            assert not engine.executions[current].inputs
            assert engine.tasks[QUOTE].get_registered_spec().priority == 3000
            engine.advance_before(OPEN + 6 * MINUTE)
            assert engine.executions[current].dispatch_seq == 1
            assert engine.tasks[QUOTE].active_id == current
            engine.commit_inputs(
                OPEN + 6 * MINUTE,
                ExecutionStarted(current),
                ExecutionFinished(current, 2),
            )
            assert not engine.list_bindings(host.name)
            assert engine.tasks[QUOTE].retry_at == OPEN + 11 * MINUTE
            assert engine.tasks[QUOTE].retries_used == 3 - allowance

    with (
        patch("seedrail_scheduler.rpc.worker_sessions.datetime") as worker,
        patch("seedrail_scheduler.rpc.recovery_routes.datetime") as recovery,
        patch("seedrail_scheduler.rpc.management_routes.datetime") as control,
    ):
        worker.now.return_value = OPEN - MINUTE
        recovery.now.return_value = OPEN + MINUTE
        control.now.return_value = OPEN + 2 * MINUTE
        asyncio.run(run_scenario(tmp_path, release_retry))


async def reopen_quote(wire: WireFaults, engine: ServiceRuntime, host: LocalWorker) -> None:
    """Reopen only Friday's root and keep the prior Monday release evidence intact.

    :param wire: A service connection that drops one response after commit.
    :param engine: Journal shared by the portfolio and market desks.
    :param host: Pricing node used to verify dispatch reservations.
    :returns: None.
    :raises AssertionError: A stale preview, repeated request or unrelated consumer changes work.
    """
    stage_quotes(engine)
    engine.commit_inputs(OPEN + 6 * MINUTE, ExecutionStarted(42), ExecutionFinished(42, 2))
    engine.commit_inputs(OPEN + 12 * MINUTE, ExecutionStarted(43), ExecutionFinished(43, 2))
    valuation = InstanceKey("valuation.UK", QUOTE.as_of_date)
    publish = InstanceKey("alert.UK", OPEN.date().replace(day=14))
    nav = TaskSpec(valuation, TaskDependency(QUOTE, "Failure"))
    alert = TaskSpec(publish, TaskDependency(valuation))
    engine.commit_inputs(OPEN + 12 * MINUTE, nav)
    engine.commit_inputs(OPEN + 12 * MINUTE, ExecutionStarted(44), ExecutionFinished(44, 0))
    assert engine.executions[44].inputs[0].execution_id == 43
    async with open_monitor(wire) as desk:
        old = (await desk.post("cascades/preview", json=QUERY)).json()
        assert old["roots"] == [43]
        engine.commit_inputs(OPEN + 12 * MINUTE, alert)
        engine.commit_inputs(OPEN + 12 * MINUTE, ExecutionStarted(45), ExecutionFinished(45, 0))
        prior = [engine.executions[eid] for eid in (43, 44, 45)]
        request = dict(
            QUERY,
            request_id="old-repair",
            token=old["token"],
            items=[dict(id=43, paused=False, extend=False)],
            priority=9000,
        )
        stale = await desk.post("cascades/run", json=request)
        assert stale.json()["code"] == "stale_recovery" and not engine.cascades
        fresh = (await desk.post("cascades/preview", json=QUERY)).json()
        assert fresh["roots"] == [43] and len(fresh["items"]) == 3
        assert fresh["items"][0]["action"] == "new" and fresh["token"] != old["token"]
        request.update(request_id="repair", token=fresh["token"])
        wire.drop.add("/v1/management/cascades")
        lost = await desk.post("cascades/run", json=request)
        assert lost.status_code >= 500
        history = (await desk.get("operations?request_id=repair")).raise_for_status().json()
        assert history["total"] == 1 and not history["partial"]
        batch = history["items"][0]
        assert batch["kind"] == "cascade" and batch["source"] == engine.source
        assert batch["status"] == "applied" and len(batch["items"]) == 1
        assert batch["items"][0]["id"] == 43 and batch["items"][0]["execution_id"] == 46
        assert (await desk.post("cascades/run", json=request)).json()["status"] == "applied"
        row = await read_quote(desk)
        assert row["priority"] == 9000 and row["remaining_retries"] == 2
        assert engine.tasks[QUOTE].spec.priority == 3000
        assert [r.execution_id for r in engine.list_bindings(host.name)] == [46]
        assert engine.executions[46].manual_action is None
        assert engine.executions[46].attempt == 4
        assert [engine.executions[i] for i in (43, 44, 45)] == prior
        assert len(engine.executions) == 46
        assert engine.tasks[valuation].attempts == [44] and engine.tasks[publish].attempts == [45]


def test_reopen_single_quote(tmp_path: Path) -> None:
    """Exercise a same-day root with a cross-day consumer and a lost acknowledgement.

    :param tmp_path: Isolated server settings and runtime.
    :returns: None.
    """
    with (
        patch("seedrail_scheduler.rpc.worker_sessions.datetime") as worker,
        patch("seedrail_scheduler.rpc.recovery_routes.datetime") as recovery,
    ):
        worker.now.return_value = OPEN - MINUTE
        recovery.now.return_value = OPEN + 13 * MINUTE
        asyncio.run(run_scenario(tmp_path, reopen_quote))
