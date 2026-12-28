"""Check manual release and forced reruns for overnight settlement."""

from datetime import timedelta

import pytest
from scenarios.cash_scenario import BALANCE, CASH_WORKER, CUTOFF, MINUTE
from scenarios.settlement_scenario import make_settlement_key
from seedrail_contracts.cascade_requests import CascadeBatch, RecoveryItem
from seedrail_contracts.task_definitions import TaskDependency, TaskSpec, TaskState
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    DispatchExpired,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
    WorkerSnapshot,
)
from seedrail_scheduler.runtime.scheduler_core import StepScheduler

MARK = TaskControl(BALANCE, ControlAction.MARK_AS_READY)
FORCE = TaskControl(BALANCE, ControlAction.FORCE_RERUN)


@pytest.mark.parametrize("action", [ControlAction.RESUME, ControlAction.MARK_AS_READY])
def test_hold_forced_payment(action):
    """Prevent a duplicate transfer after a desk pauses and releases a forced payment.

    :param action: Resume through the schedule or immediately release the held payment.
    :returns: None.
    :raises AssertionError: The same forced attempt acquires automatic retries after a hold.
    """
    engine = StepScheduler()
    payment = TaskSpec(BALANCE, expected_exit_codes=[0], retries=2)
    engine.post_events(CUTOFF, payment, TaskControl(BALANCE, ControlAction.CANCEL))
    engine.step_frame()
    engine.post_events(CUTOFF, FORCE)
    assert not engine.step_frame().dispatches
    hold = RecoveryItem(2, TaskState.READY, True, None)
    engine.post_events(CUTOFF, CascadeBatch("bank", "hold", "approved", (hold,)))
    engine.step_frame()
    assert engine.tasks[BALANCE].state == TaskState.PAUSED
    engine.post_events(CUTOFF + MINUTE, CASH_WORKER, TaskControl(BALANCE, action))
    (run,) = engine.step_frame().dispatches
    assert run.execution_id == 2
    engine.post_events(CUTOFF + MINUTE, ExecutionStarted(2), ExecutionFinished(2, 1))
    assert not engine.step_frame().dispatches
    assert engine.tasks[BALANCE].state == TaskState.FAILURE and len(engine.executions) == 2
    assert engine.executions[2].forced_rerun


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


@pytest.mark.parametrize("waiting_state", [TaskState.WAIT_TIME, TaskState.WAIT_DEPENDENCY])
def test_release_waiting_retry(waiting_state):
    """Release a retry before its scheduled time or while the bank file is missing.

    :param waiting_state: Condition holding the second execution in the queue.
    :returns: None.
    :raises AssertionError: Release creates another attempt or resets the retry budget.
    """
    scheduler = StepScheduler()
    ledger = TaskSpec(
        BALANCE,
        TaskDependency(make_settlement_key("statement")),
        expected_exit_codes=[0],
        retries=1,
        retry_delay=MINUTE,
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
        TaskSpec(
            BALANCE,
            deadline=CUTOFF + MINUTE,
            expected_exit_codes=[0],
            retries=1,
            retry_delay=2 * MINUTE,
        ),
    )
    scheduler.step_frame()
    scheduler.post_events(CUTOFF, ExecutionStarted(1), ExecutionFinished(1, 2))
    scheduler.step_frame()
    expiry = scheduler.step_frame()
    assert expiry.at == CUTOFF + MINUTE + timedelta.resolution
    assert not expiry.reconcile and expiry.completed[0].execution_id == 2
    assert expiry.completed[0].outcome == TaskState.OVERDUE
    assert scheduler.tasks[BALANCE].state == TaskState.OVERDUE
    assert scheduler.tasks[BALANCE].result_id == 2
    assert scheduler.executions[1].outcome == TaskState.FAILURE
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
        expected_exit_codes=[0],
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
    scheduler.post_events(
        CUTOFF,
        CASH_WORKER,
        TaskSpec(BALANCE, expected_exit_codes=[0], deadline=CUTOFF, timeout=MINUTE),
    )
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
