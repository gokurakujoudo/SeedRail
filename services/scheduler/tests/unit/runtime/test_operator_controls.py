"""Check exclusive attempts and manual start rules for overnight settlement."""

import pytest
from scenarios.cash_scenario import BALANCE, CASH_WORKER, CUTOFF, MINUTE
from seedrail_contracts.cascade_requests import CascadeBatch, RecoveryItem
from seedrail_contracts.task_definitions import TaskSpec, TaskState
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionAccepted,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
    WorkerSnapshot,
)
from seedrail_scheduler.runtime.scheduler_core import StepScheduler

MARK = TaskControl(BALANCE, ControlAction.MARK_AS_READY)
FORCE = TaskControl(BALANCE, ControlAction.FORCE_RERUN)
STOP = TaskControl(BALANCE, ControlAction.CANCEL)


def test_reopen_corrected_payment():
    """Force a fresh payment check after confirming a paused repair outside SeedRail.

    :returns: None.
    :raises AssertionError: The new check inherits the repair window, result or retry policy.
    """
    engine = StepScheduler()
    payment = TaskSpec(BALANCE, deadline=CUTOFF - MINUTE, retries=2, expected_exit_codes=[0])
    engine.post_events(CUTOFF, CASH_WORKER, payment)
    engine.step_frame()
    window = CUTOFF + 3 * MINUTE
    item = RecoveryItem(1, TaskState.OVERDUE, True, window)
    engine.post_events(CUTOFF, CascadeBatch("bank", "repair", "approved", (item,)))
    engine.step_frame()
    ledger = engine.tasks[BALANCE]
    assert ledger.retry_deadline == window and ledger.state == TaskState.PAUSED
    engine.post_events(CUTOFF, TaskControl(BALANCE, "mark_as_success", reason="Bank confirmed."))
    engine.step_frame()
    assert ledger.correction_count == 1 and ledger.result_id == 2
    engine.post_events(CUTOFF, FORCE)
    (attempt,) = engine.step_frame().dispatches
    assert ledger.retry_deadline is attempt.deadline_override is ledger.result_id is None
    assert ledger.correction_count == 0 and attempt.task_instance_version == 0
    engine.post_events(CUTOFF, ExecutionStarted(3), ExecutionFinished(3, 7))
    assert not engine.step_frame().dispatches
    assert ledger.state == TaskState.FAILURE and ledger.result_id == 3
    assert engine.executions[2].state == TaskState.MANUALLY_SUCCEEDED
    assert engine.executions[2].deadline_override == window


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
    scheduler.post_events(
        CUTOFF,
        CASH_WORKER,
        TaskSpec(BALANCE, expected_exit_codes=[0], retries=1, retry_delay=MINUTE),
    )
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


def test_reject_abolition_without_success():
    """Reject attempts to abolish a pending, running or failed reconciliation.

    :returns: None.
    :raises AssertionError: An operator invalidates a result that never succeeded.
    """
    scheduler = StepScheduler()
    revoke = TaskControl(BALANCE, ControlAction.ABOLISH)
    scheduler.post_events(CUTOFF, TaskSpec(BALANCE, expected_exit_codes=[0]), revoke)
    assert "Success" in scheduler.step_frame().rejected[0]
    scheduler.post_events(CUTOFF, CASH_WORKER, revoke)
    assert "Ready" in scheduler.step_frame().rejected[0]
    scheduler.post_events(CUTOFF, ExecutionStarted(1), revoke)
    assert "Running" in scheduler.step_frame().rejected[0]
    scheduler.post_events(CUTOFF, ExecutionFinished(1, 1), revoke)
    assert "Failure" in scheduler.step_frame().rejected[0]
    assert scheduler.tasks[BALANCE].state == TaskState.FAILURE


def test_abolish_latest_balance():
    """Withdraw the latest bank file and publish the next failed correction.

    :returns: None.
    :raises AssertionError: An old success resurfaces or a withdrawal edits history.
    """
    scheduler = StepScheduler()
    revoke = TaskControl(BALANCE, ControlAction.ABOLISH)
    scheduler.post_events(CUTOFF, CASH_WORKER, TaskSpec(BALANCE, expected_exit_codes=[2]))
    scheduler.step_frame()
    ledger = scheduler.tasks[BALANCE]
    for eid, code in enumerate([2, 1, 2], start=1):
        if eid > 1:
            scheduler.post_events(CUTOFF, FORCE)
            scheduler.step_frame()
        scheduler.post_events(CUTOFF, ExecutionStarted(eid), ExecutionFinished(eid, code))
        scheduler.step_frame()
    assert ledger.state == ledger.phase == TaskState.SUCCESS
    history = scheduler.executions.copy()
    scheduler.post_events(CUTOFF, revoke, revoke)
    frame = scheduler.step_frame()
    assert len(frame.rejected) == 1 and not frame.completed
    assert ledger.state == TaskState.ABOLISHED and ledger.result_id == 3
    assert scheduler.executions[3].outcome == history[3].outcome == TaskState.SUCCESS
    assert scheduler.executions[3].state == TaskState.ABOLISHED
    assert scheduler.executions[1] == history[1]
    assert frame.changes[-1].after == TaskState.ABOLISHED
    scheduler.post_events(CUTOFF, FORCE)
    assert scheduler.step_frame().dispatches[0].execution_id == 4
    scheduler.post_events(CUTOFF, ExecutionStarted(4), ExecutionFinished(4, 0))
    assert scheduler.step_frame().completed[0].outcome == TaskState.FAILURE
    assert ledger.state == TaskState.FAILURE and ledger.result_id == 4
    scheduler.post_events(CUTOFF, FORCE)
    scheduler.step_frame()
    scheduler.post_events(CUTOFF, ExecutionStarted(5), ExecutionFinished(5, 2))
    scheduler.step_frame()
    assert ledger.state == TaskState.SUCCESS and ledger.result_id == 5


@pytest.mark.parametrize(
    "action, retained",
    [
        (ControlAction.ABOLISH, TaskState.ABOLISHED),
        (ControlAction.CANCEL, TaskState.CANCELLED),
        (ControlAction.SKIP, TaskState.SKIPPED),
    ],
)
def test_reflect_execution_failure_after_intervention(action, retained):
    """Keep earlier decisions in history when the latest settlement attempt fails.

    :param action: Desk decision before a failed correction.
    :param retained: Result of the original operator decision.
    :returns: None.
    :raises AssertionError: The frame conflates the execution and instance transitions.
    """
    scheduler = StepScheduler()
    scheduler.post_events(CUTOFF, TaskSpec(BALANCE, expected_exit_codes=[0]))
    scheduler.step_frame()
    if action == ControlAction.ABOLISH:
        scheduler.post_events(CUTOFF, CASH_WORKER)
        scheduler.step_frame()
        scheduler.post_events(CUTOFF, ExecutionStarted(1), ExecutionFinished(1, 0))
        scheduler.step_frame()
    scheduler.post_events(CUTOFF, TaskControl(BALANCE, action))
    decision = scheduler.step_frame()
    assert not decision.rejected and decision.changes[-1].after == retained
    assert len(decision.completed) == (0 if action == ControlAction.ABOLISH else 1)
    scheduler.post_events(CUTOFF, CASH_WORKER, FORCE)
    (correction,) = scheduler.step_frame().dispatches
    assert correction.execution_id == 2
    scheduler.post_events(CUTOFF, ExecutionStarted(2))
    scheduler.step_frame()
    assert scheduler.executions[2].state == TaskState.RUNNING
    scheduler.post_events(CUTOFF + MINUTE, ExecutionFinished(2, 7))
    frame = scheduler.step_frame()
    (closed,) = frame.completed
    (change,) = frame.changes
    assert closed.execution_id == 2 and closed.state == TaskState.FAILURE
    assert change.key == BALANCE and change.before == TaskState.RUNNING
    assert change.after == scheduler.tasks[BALANCE].state == TaskState.FAILURE
    assert scheduler.executions[1].state == retained
