"""Check exclusive attempts and manual start rules for overnight settlement."""

from datetime import timedelta

import pytest
from scenarios.cash_scenario import BALANCE, CASH_WORKER, CUTOFF, MINUTE
from scenarios.settlement_scenario import make_settlement_key
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    DispatchExpired,
    ExecutionAccepted,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
    WorkerSnapshot,
)
from seedrail_scheduler.domain.task_definitions import TaskDependency, TaskSpec, TaskState
from seedrail_scheduler.runtime.scheduler_core import StepScheduler

MARK = TaskControl(BALANCE, ControlAction.MARK_AS_READY)
FORCE = TaskControl(BALANCE, ControlAction.FORCE_RERUN)
STOP = TaskControl(BALANCE, ControlAction.CANCEL)


@pytest.mark.parametrize("wait_for_time", [False, True])
def test_mark_waiting_balance_ready(wait_for_time):
    """Release the first reconciliation while a bank statement is missing.

    :param wait_for_time: Whether the earliest start is also in the future.
    :returns: None.
    :raises AssertionError: A timer, dependency or duplicate command creates an extra job.
    """
    scheduler = StepScheduler()
    parent = make_settlement_key("bank")
    earliest = CUTOFF + MINUTE if wait_for_time else CUTOFF
    scheduler.post_events(
        CUTOFF,
        TaskSpec(
            BALANCE,
            TaskDependency(parent),
            not_before=earliest,
            deadline=CUTOFF + 2 * MINUTE,
            tags={"FX"},
        ),
    )
    scheduler.step_frame()
    ledger = scheduler.tasks[BALANCE]
    assert ledger.phase == (TaskState.WAIT_TIME if wait_for_time else TaskState.WAIT_DEPENDENCY)
    seeded = scheduler.executions[ledger.active_id]
    assert seeded.state == ledger.phase and seeded.queued_at == CUTOFF
    assert seeded.attempt == 1 and seeded.manual_action is None
    override_at = CUTOFF + timedelta(seconds=15)
    scheduler.post_events(override_at, FORCE, MARK, MARK, CASH_WORKER)
    ready = scheduler.step_frame()
    assert len(ready.rejected) == 2
    assert "Stop execution 1" in ready.rejected[0] and "execution=1" in ready.rejected[1]
    assert ledger.active_id == seeded.execution_id
    promoted = scheduler.executions[ledger.active_id]
    assert promoted.state == TaskState.READY
    assert promoted.queued_at == seeded.queued_at and promoted.attempt == seeded.attempt
    assert len(scheduler.executions) == 1
    assert ledger.state == TaskState.READY and ledger.attempts == [1]
    assert not ready.dispatches and ready.occupied == {"cash-desk": 0}
    assert ready.next_at is None and ledger.decision is None
    assert scheduler.executions[1].queued_at == CUTOFF
    assert scheduler.executions[1].dispatched_at is None
    with pytest.raises(ValueError, match="Stop execution 1"):
        scheduler.queue_execution(ledger)

    scheduler.post_events(override_at, ExecutionStarted(1), TaskSpec(parent, tags={"bank"}))
    rejected = scheduler.step_frame()
    assert "before dispatch" in rejected.rejected[0]
    assert ledger.phase == TaskState.READY
    later = CUTOFF + 3 * MINUTE
    scheduler.post_events(later, WorkerSnapshot("FX desk", 1, {"FX"}))
    (attempt,) = scheduler.step_frame().dispatches
    assert attempt.execution_id == 1 and attempt.inputs == ()
    assert attempt.manual_action == ControlAction.MARK_AS_READY
    assert attempt.worker == "FX desk" and attempt.dispatched_at == later
    scheduler.post_events(later, DispatchExpired(1))
    assert scheduler.step_frame().rejected
    scheduler.post_events(later, ExecutionStarted(1), ExecutionFinished(1, 0))
    done = scheduler.step_frame()
    assert not done.reconcile and not done.warnings
    assert ledger.state == TaskState.SUCCESS


def test_confirm_stop_before_new_execution():
    """Block another settlement while dispatched, acknowledged, running or waiting for a slot.

    :returns: None.
    :raises AssertionError: A second attempt overlaps the first or takes another slot.
    """
    scheduler = StepScheduler()
    scheduler.post_events(CUTOFF, CASH_WORKER, TaskSpec(BALANCE))
    scheduler.step_frame()
    ledger = scheduler.tasks[BALANCE]
    for feedback in [(), (ExecutionAccepted(1),), (ExecutionStarted(1),)]:
        scheduler.post_events(CUTOFF, *feedback, FORCE, MARK)
        blocked = scheduler.step_frame()
        assert len(blocked.rejected) == 2 and not blocked.dispatches
        assert "Stop execution 1" in blocked.rejected[0] and "execution=1" in blocked.rejected[1]
        assert blocked.occupied == {"cash-desk": 1} and ledger.attempts == [1]

    scheduler.post_events(CUTOFF, STOP, WorkerSnapshot("cash-desk", 0), MARK, FORCE, FORCE)
    queued = scheduler.step_frame()
    assert queued.completed[0].outcome == TaskState.CANCELLED
    assert len(queued.rejected) == 2 and "Use Force Rerun" in queued.rejected[0]
    assert ledger.attempts == [1, 2] and ledger.active_id == 2
    assert ledger.state == TaskState.READY and not queued.dispatches
    assert scheduler.executions[2].manual_action == ControlAction.FORCE_RERUN
    scheduler.post_events(CUTOFF, ExecutionFinished(1, 0), CASH_WORKER)
    assert scheduler.step_frame().dispatches[0].execution_id == 2
    assert scheduler.executions[1].outcome == TaskState.CANCELLED


def test_cancel_scheduled_retry_before_forcing_run():
    """Stop the pending retry before creating a replacement for a failed transfer.

    :returns: None.
    :raises AssertionError: A delayed retry or its timer survives explicit cancellation.
    """
    scheduler = StepScheduler()
    scheduler.post_events(CUTOFF, CASH_WORKER, TaskSpec(BALANCE, retries=1, retry_delay=MINUTE))
    scheduler.step_frame()
    scheduler.post_events(CUTOFF, ExecutionStarted(1), ExecutionFinished(1, 2), FORCE)
    blocked = scheduler.step_frame()
    ledger = scheduler.tasks[BALANCE]
    assert "Stop execution 2" in blocked.rejected[0]
    assert len(blocked.rejected) == 1
    assert scheduler.executions[2].state == TaskState.WAIT_TIME
    assert scheduler.executions[2].manual_action is None
    assert ledger.active_id == 2 and ledger.phase == TaskState.WAIT_TIME
    assert scheduler.executions[2].worker is None and ledger.attempts == [1, 2]
    scheduler.post_events(CUTOFF, STOP, FORCE)
    replacement = scheduler.step_frame()
    assert replacement.completed[0].execution_id == 2
    assert replacement.completed[0].outcome == TaskState.CANCELLED
    assert replacement.dispatches[0].execution_id == 3
    assert ledger.attempts == [1, 2, 3] and ledger.retry_at is None
    assert not scheduler.advance_clock(CUTOFF + 2 * MINUTE)


@pytest.mark.parametrize("waiting_state", [TaskState.WAIT_TIME, TaskState.WAIT_DEPENDENCY])
def test_release_waiting_retry(waiting_state):
    """Release a retry before its scheduled time or while the bank file is missing.

    :param waiting_state: Condition holding the second execution in the queue.
    :returns: None.
    :raises AssertionError: Release creates another attempt or resets the retry budget.
    """
    scheduler = StepScheduler()
    ledger = TaskSpec(
        BALANCE, TaskDependency(make_settlement_key("statement")), retries=1, retry_delay=MINUTE
    )
    scheduler.post_events(CUTOFF, CASH_WORKER, ledger)
    scheduler.step_frame()
    scheduler.post_events(CUTOFF, MARK)
    (first,) = scheduler.step_frame().dispatches
    scheduler.post_events(
        CUTOFF, ExecutionStarted(first.execution_id), ExecutionFinished(first.execution_id, 2)
    )
    scheduler.step_frame()
    if waiting_state == TaskState.WAIT_DEPENDENCY:
        scheduler.advance_clock(CUTOFF + MINUTE)
    task = scheduler.tasks[BALANCE]
    pending = scheduler.executions[task.active_id]
    assert pending.attempt == 2 and pending.state == waiting_state
    assert pending.manual_action is None
    release_time = scheduler.now + timedelta(seconds=10)
    scheduler.post_events(release_time, MARK, MARK)
    frame = scheduler.step_frame()
    assert len(frame.rejected) == 1 and "Ready" in frame.rejected[0]
    (released,) = frame.dispatches
    assert released.execution_id == pending.execution_id
    assert released.attempt == pending.attempt and released.queued_at == pending.queued_at
    assert (
        released.state == TaskState.READY and released.manual_action == ControlAction.MARK_AS_READY
    )
    assert released.inputs == () and task.decision is None and task.retry_at is None
    assert task.retries_used == 1 and frame.next_at is None
    scheduler.post_events(
        release_time,
        ExecutionStarted(released.execution_id),
        ExecutionFinished(released.execution_id, 3),
    )
    assert not scheduler.step_frame().dispatches
    assert task.state == TaskState.FAILURE and task.active_id is None
    assert task.attempts == [first.execution_id, pending.execution_id]
    assert scheduler.get_next_time() is None


def test_expire_retry_without_worker_confirmation():
    """Close the pending retry when the settlement cutoff precedes its release.

    :returns: None.
    :raises AssertionError: An undispatched retry requires a worker to confirm expiry.
    """
    scheduler = StepScheduler()
    scheduler.post_events(
        CUTOFF,
        CASH_WORKER,
        TaskSpec(BALANCE, deadline=CUTOFF + MINUTE, retries=1, retry_delay=2 * MINUTE),
    )
    scheduler.step_frame()
    scheduler.post_events(CUTOFF, ExecutionStarted(1), ExecutionFinished(1, 2))
    scheduler.step_frame()
    expiry = scheduler.step_frame()
    assert expiry.at == CUTOFF + MINUTE + timedelta.resolution
    assert not expiry.reconcile and expiry.completed[0].execution_id == 2
    assert expiry.completed[0].outcome == TaskState.OVERDUE
    assert scheduler.tasks[BALANCE].active_id is None
    assert scheduler.get_next_time() is None


def test_resume_window_after_manual_failure():
    """Apply the normal bank window and dependency check to an automatic retry.

    :returns: None.
    :raises AssertionError: The operator's one-time override leaks into another attempt.
    """
    scheduler = StepScheduler()
    opening = CUTOFF + 3 * MINUTE
    closing = opening + MINUTE
    ledger = TaskSpec(
        BALANCE,
        TaskDependency(make_settlement_key("bank")),
        not_before=opening,
        deadline=closing,
        retries=1,
        retry_delay=MINUTE,
    )
    scheduler.post_events(CUTOFF, CASH_WORKER, ledger, MARK)
    initial = scheduler.step_frame()
    assert not initial.dispatches and "Initialized" in initial.rejected[0]
    scheduler.post_events(CUTOFF, MARK)
    assert scheduler.step_frame().dispatches[0].manual_action == ControlAction.MARK_AS_READY
    scheduler.post_events(CUTOFF, ExecutionStarted(1), ExecutionFinished(1, 1))
    assert scheduler.step_frame().next_at == opening
    assert scheduler.executions[2].manual_action is None
    assert not scheduler.step_frame().dispatches
    assert scheduler.tasks[BALANCE].state == TaskState.WAIT_DEPENDENCY
    expired = scheduler.step_frame()
    assert expired.at == closing + timedelta.resolution
    assert expired.completed[0].outcome == TaskState.OVERDUE


def test_force_reload_outside_original_window():
    """Force a retired day's import after cutoff and retain the execution timeout.

    :returns: None.
    :raises AssertionError: A forced execution expires on start or loses its timeout.
    """
    scheduler = StepScheduler()
    scheduler.post_events(CUTOFF, CASH_WORKER, TaskSpec(BALANCE, deadline=CUTOFF, timeout=MINUTE))
    scheduler.step_frame()
    scheduler.post_events(CUTOFF, ExecutionStarted(1), ExecutionFinished(1, 1))
    scheduler.step_frame()
    later = CUTOFF + 3 * MINUTE
    scheduler.post_events(later, FORCE)
    assert scheduler.step_frame().dispatches[0].manual_action == ControlAction.FORCE_RERUN
    scheduler.post_events(later, ExecutionStarted(2))
    started = scheduler.step_frame()
    assert not started.warnings and not started.reconcile
    assert scheduler.step_frame().completed[0].outcome == TaskState.ERROR


@pytest.mark.parametrize(
    "action, outcome",
    [
        (None, TaskState.OVERDUE),
        (ControlAction.CANCEL, TaskState.CANCELLED),
        (ControlAction.SKIP, TaskState.SKIPPED),
        (ControlAction.ABOLISH, TaskState.ABOLISHED),
    ],
)
def test_force_undispatched_balance(action, outcome):
    """Queue a fresh settlement after the seed closed without a worker.

    :param action: Operator decision or no action for a missed cutoff.
    :param outcome: Expected result of the first execution.
    :returns: None.
    :raises AssertionError: The original record changes or a duplicate rerun opens.
    """
    scheduler = StepScheduler()
    scheduler.post_events(CUTOFF, TaskSpec(BALANCE, deadline=CUTOFF))
    scheduler.step_frame()
    if action:
        scheduler.post_events(CUTOFF, TaskControl(BALANCE, action))
    (original,) = scheduler.step_frame().completed
    assert original.state == outcome and original.dispatched_at is None
    scheduler.post_events(CUTOFF + MINUTE, MARK, FORCE, FORCE)
    queued = scheduler.step_frame()
    task = scheduler.tasks[BALANCE]
    assert len(queued.rejected) == 2 and "Stop execution 2" in queued.rejected[1]
    assert task.state == TaskState.READY and task.attempts == [1, 2]
    assert scheduler.executions[task.active_id].manual_action == ControlAction.FORCE_RERUN
    assert scheduler.executions[1] == original and not queued.dispatches
