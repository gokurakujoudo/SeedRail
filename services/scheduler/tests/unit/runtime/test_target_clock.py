"""Resolve simultaneous controls and stop confirmations on the Friday market clock."""

from datetime import timedelta
from pathlib import Path

import pytest
from seedrail_contracts.cascade_requests import (
    CascadeBatch,
    CascadeRequest,
    RecoveryChoice,
    RecoveryEnvelope,
    RecoveryItem,
)
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.task_definitions import InstanceKey, TaskDependency, TaskSpec, TaskState
from seedrail_contracts.worker_dispatch import ExecutionReport
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
    WorkerSnapshot,
    WorkerUpdate,
)
from seedrail_scheduler.rpc.recovery_graph import describe_action, inspect_paths
from seedrail_scheduler.rpc.recovery_routes import build_selection
from seedrail_scheduler.store.service_runtime import ServiceRuntime
from target_examples import MINUTE, OPEN, QUOTE, stage_quotes

MARKET = WorkerSnapshot("market", 1, managed=True)
CUTOFF = OPEN + 60 * MINUTE
PUBLISH = InstanceKey("publish.UK", OPEN.date().replace(day=14))


def test_release_without_capacity(tmp_path: Path) -> None:
    """Release a delayed retry with no slot and restore capacity at the original retry time.

    :param tmp_path: Private journal of the Friday opening.
    :returns: None.
    :raises AssertionError: The release duplicates the order or grants an extra retry.
    """
    with ServiceRuntime(tmp_path / "opening.sqlite") as desk:
        desk.commit_inputs(OPEN - MINUTE, MARKET)
        stage_quotes(desk)
        release = TaskControl(
            QUOTE,
            ControlAction.MARK_AS_READY,
            3,
            expected_execution_id=42,
            expected_state=TaskState.WAIT_TIME,
            expected_correction=0,
        )
        desk.commit_inputs(OPEN + 2 * MINUTE, WorkerSnapshot("market", 0), release)
        task = desk.tasks[QUOTE]
        assert task.active_id == 42 and task.state == "Ready" and task.retry_at is None
        assert task.retries_used == 1 and not task.decision
        assert not desk.list_bindings("market") and not desk.current_frame.dispatches
        desk.commit_inputs(OPEN + 5 * MINUTE, MARKET)
        assert [run.execution_id for run in desk.current_frame.dispatches] == [42]
        assert not desk.executions[42].inputs and desk.executions[42].dispatch_seq == 1
        desk.commit_inputs(OPEN + 6 * MINUTE, ExecutionStarted(42), ExecutionFinished(42, 2))
        assert task.state == "WaitTime" and task.retry_at == OPEN + 11 * MINUTE
        assert not desk.list_bindings("market") and task.active_id == 43
        desk.commit_inputs(OPEN + 12 * MINUTE, ExecutionStarted(43), ExecutionFinished(43, 2))
        assert task.state == "Failure" and task.attempts == [41, 42, 43]
        assert task.active_id is None and not desk.list_bindings("market")


def test_simultaneous_stop(tmp_path: Path) -> None:
    """Cancel the new retry in the same frame, while an old interrupt cannot target it.

    :param tmp_path: Temporary journal of the UK feed.
    :returns: None.
    :raises AssertionError: The stop applies before feedback or an old interrupt crosses attempts.
    """
    with ServiceRuntime(tmp_path / "stop.sqlite") as desk:
        desk.commit_inputs(
            OPEN,
            MARKET,
            TaskSpec(QUOTE, retries=2, retry_delay=5 * MINUTE, expected_exit_codes=(0,)),
        )
        desk.commit_inputs(OPEN, ExecutionStarted(1))
        interrupt = TaskControl(QUOTE, ControlAction.INTERRUPT, 0, expected_execution_id=1)
        cancel = TaskControl(QUOTE, ControlAction.CANCEL, 0)
        desk.commit_inputs(OPEN, interrupt, cancel, ExecutionFinished(1, 2))
        assert len(desk.current_frame.rejected) == 1
        assert "Execution 2" in desk.current_frame.rejected[0]
        assert desk.executions[1].outcome == "Failure" and desk.executions[2].outcome == "Cancelled"
        assert desk.tasks[QUOTE].attempts == [1, 2] and desk.tasks[QUOTE].state == "Cancelled"
        assert desk.tasks[QUOTE].active_id is None and not desk.list_bindings("market")
        assert not desk.current_frame.stop_requests and not desk.get_next_time()


@pytest.mark.parametrize("priority", [3000, 9000])
def test_hold_forced_quote(tmp_path: Path, priority: int) -> None:
    """Preserve a forced run's retry policy through a pause and a second direct release.

    :param tmp_path: One expired registration that has never reached a Worker.
    :param priority: Current or revised dispatch priority.
    :returns: None.
    :raises AssertionError: An expired record changes or a forced failure silently retries.
    """
    with ServiceRuntime(tmp_path / "expired.sqlite") as desk:
        desk.commit_inputs(
            OPEN, TaskSpec(QUOTE, deadline=OPEN, retries=2, expected_exit_codes=(0,))
        )
        desk.advance_before(OPEN + MINUTE)
        original = desk.executions[1]
        assert original.outcome == "Overdue" and original.dispatch_seq == 0
        force = TaskControl(QUOTE, ControlAction.FORCE_RERUN, 0, priority=priority)
        desk.commit_inputs(OPEN + MINUTE, force)
        task = desk.tasks[QUOTE]
        assert task.task_instance_version == (0 if priority == 3000 else 1)
        assert task.active_id == 2 and task.state == "Ready" and desk.executions[2].forced_rerun
        assert not desk.current_frame.dispatches and desk.executions[1] == original
        hold = RecoveryItem(2, TaskState.READY, True, CUTOFF)
        desk.commit_inputs(OPEN + MINUTE, CascadeBatch("alice", "hold", "delay", (hold,)))
        assert task.state == "Paused" and desk.executions[2].manual_action is None
        direct = TaskControl(QUOTE, ControlAction.MARK_AS_READY, priority=priority)
        desk.commit_inputs(OPEN + 2 * MINUTE, MARKET, direct)
        assert desk.executions[2].forced_rerun and task.active_id == 2
        desk.commit_inputs(OPEN + 2 * MINUTE, ExecutionStarted(2), ExecutionFinished(2, 2))
        assert task.state == "Failure" and task.active_id is None
        assert not desk.get_next_time() and not desk.list_bindings("market")
        assert desk.executions[1] == original and len(desk.executions) == 2


@pytest.mark.parametrize(
    ("reason", "late", "status", "outcome"),
    [
        ("interrupt", False, "applied", "Interrupted"),
        ("interrupt", True, "refresh", "Interrupted"),
        ("exit", False, "refresh", "Success"),
    ],
)
def test_interrupt_at_cutoff(
    tmp_path: Path, reason: str, late: bool, status: str, outcome: str
) -> None:
    """Compare a stop at 10:00 with a late stop and a natural exit at the same boundary.

    :param tmp_path: Isolated pricing journal.
    :param reason: Authoritative result from the process host.
    :param late: Deliver the stop one microsecond after the cutoff.
    :param status: Expected recovery outcome.
    :param outcome: Expected result of the original attempt.
    :returns: None.
    :raises AssertionError: Capacity leaks or the old report settles the successor twice.
    """
    with ServiceRuntime(tmp_path / "stop.sqlite") as desk:
        desk.commit_inputs(OPEN, MARKET, TaskSpec(QUOTE, deadline=CUTOFF))
        desk.commit_inputs(OPEN, ExecutionStarted(1), TaskSpec(PUBLISH, TaskDependency(QUOTE)))
        batch = CascadeBatch(
            "alice", "reopen", "bound", (RecoveryItem(1, TaskState.RUNNING, False, CUTOFF),)
        )
        desk.commit_inputs(CUTOFF - MINUTE, batch)
        receipt = desk.cascades["alice", "reopen"]
        assert desk.current_frame.stop_requests == [1] and receipt.status == "waiting"
        assert [run.execution_id for run in desk.list_bindings("market")] == [1]
        assert describe_action(desk, desk.tasks[QUOTE])[0] == "blocked"
        end = CUTOFF + (timedelta.resolution if late else timedelta())
        report = ExecutionReport(
            source=desk.source,
            execution_id=1,
            ticket="friday",
            accepted_at=OPEN,
            started_at=OPEN,
            finished_at=end,
            exit_code=0 if reason == "exit" else None,
            reason=reason,
        )
        result = WorkerUpdate(1, MARKET.name, 1, report)
        desk.commit_inputs(end, result)
        assert receipt.status == status and desk.executions[1].outcome == outcome
        if status == "applied":
            assert receipt.results == (3,) and desk.tasks[QUOTE].active_id == 3
            assert desk.executions[3].dispatched_at == CUTOFF and not desk.executions[2].inputs
        elif reason == "exit":
            assert not receipt.results and desk.tasks[QUOTE].attempts == [1]
            assert desk.executions[2].inputs[0].execution_id == 1
        else:
            assert not receipt.results and desk.tasks[QUOTE].attempts == [1]
            assert (
                not desk.list_bindings("market") and desk.tasks[PUBLISH].state == "WaitDependency"
            )
        saved = dict(desk.executions)
        bookings = desk.list_bindings("market")
        desk.commit_inputs(end + MINUTE, result)
        assert desk.executions == saved and desk.list_bindings("market") == bookings
        assert not desk.current_frame.dispatches


def test_recovery_boundary(tmp_path: Path) -> None:
    """Require an explicit hold or extension after the last permissible start.

    :param tmp_path: A registered quote and its dispatch withdrawal.
    :returns: None.
    :raises AssertionError: A preview treats a previous dispatch as an ordinary wait.
    """
    with ServiceRuntime(tmp_path / "boundary.sqlite") as desk:
        desk.commit_inputs(OPEN, TaskSpec(QUOTE, deadline=CUTOFF))
        query = CascadeRequest(key=QUOTE, start=OPEN.date(), end=OPEN.date())
        envelope = RecoveryEnvelope(principal="alice", folders=("",), request=query, confirm=False)
        graph = inspect_paths(desk, envelope)
        chosen = RecoveryChoice(id=1, paused=False, extend=False)
        request = query.model_copy(update={"token": graph.token, "items": (chosen,)})
        assert build_selection(request, graph, CUTOFF)[0].deadline == CUTOFF
        late = CUTOFF + timedelta.resolution
        with pytest.raises(ProtocolError) as invalid:
            build_selection(request, graph, late)
        assert invalid.value.code == "deadline_passed"
        paused = request.model_copy(update={"items": (chosen.model_copy(update={"paused": True}),)})
        assert build_selection(paused, graph, late)[0].paused
        extra = chosen.model_copy(update={"extend": True})
        extend = request.model_copy(update={"items": (extra,), "minutes": 1})
        assert build_selection(extend, graph, late)[0].deadline == CUTOFF + MINUTE
        assert desk.tasks[QUOTE].manual_revision == 0
        desk.commit_inputs(CUTOFF, MARKET)
        desk.commit_inputs(CUTOFF, WorkerSnapshot("market", 0), WorkerUpdate(1, "market", 1, None))
        assert not desk.list_bindings("market") and desk.executions[1].dispatch_seq == 1
        assert describe_action(desk, desk.tasks[QUOTE])[0] == "blocked"
