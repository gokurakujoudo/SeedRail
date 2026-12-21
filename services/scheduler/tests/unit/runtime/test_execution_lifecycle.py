"""Exercise worker and operator mistakes during overnight cash settlement."""

from datetime import timedelta

import pytest
from scenarios.cash_scenario import BALANCE, CASH_WORKER, CUTOFF, MINUTE
from scenarios.settlement_scenario import DAY, LOCAL_WORKER, OPEN_TIME, make_settlement_key
from seedrail_contracts.task_definitions import TaskDependency, TaskSpec, TaskState
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    DispatchExpired,
    ExecutionAccepted,
    ExecutionFinished,
    ExecutionStarted,
    ExecutionSuperseded,
    TaskControl,
    WorkerSnapshot,
)
from seedrail_scheduler.runtime.scheduler_core import StepScheduler


def test_retry_ignores_previous_timeout():
    """Wait for the actual retry time when a failed import left a timer behind.

    :returns: None.
    :raises AssertionError: A stale timeout interrupts the next attempt.
    """
    scheduler = StepScheduler()
    scheduler.post_events(
        CUTOFF,
        CASH_WORKER,
        TaskSpec(
            BALANCE, timeout=MINUTE, expected_exit_codes=[0], retries=1, retry_delay=3 * MINUTE
        ),
    )
    scheduler.step_frame()
    scheduler.post_events(CUTOFF, ExecutionStarted(1), ExecutionFinished(1, 2))
    due = CUTOFF + 3 * MINUTE
    assert scheduler.step_frame().next_at == due
    assert not scheduler.advance_clock(due - timedelta.resolution)
    assert scheduler.step_frame().dispatches[0].attempt == 2
    assert not scheduler.advance_clock(due + timedelta.resolution)


def test_rerun_of_missing_ledger():
    """Explain which ledger the operator must register before a rerun.

    :returns: None.
    :raises AssertionError: The diagnostic loses the action or the desk.
    """
    scheduler = StepScheduler()
    scheduler.post_events(CUTOFF, TaskControl(BALANCE, ControlAction.FORCE_RERUN))
    (message,) = scheduler.step_frame().rejected
    assert "rerun" in message and "FX" in message and "roll_balance" in message
    assert not scheduler.tasks


def test_pending_deadline_reconciliation_and_duplicate_expiry():
    """Keep a pending slot until the worker confirms the missed deadline.

    :returns: None.
    :raises AssertionError: The observed schedule differs from the expected outcome.
    """
    scheduler = StepScheduler()
    scheduler.post_events(
        OPEN_TIME,
        WorkerSnapshot("sim", 1),
        TaskSpec(make_settlement_key(0), deadline=OPEN_TIME),
        TaskSpec(make_settlement_key(1)),
    )
    assert scheduler.step_frame().dispatches[0].key == make_settlement_key(0)
    scheduler.post_events(OPEN_TIME, ExecutionAccepted(1))
    assert scheduler.step_frame().occupied["sim"] == 1
    expiry = scheduler.step_frame()
    assert expiry.reconcile == [1]
    assert not expiry.dispatches
    scheduler.post_events(expiry.at, DispatchExpired(1), DispatchExpired(1))
    frame = scheduler.step_frame()
    assert len(frame.completed) == 1
    assert scheduler.tasks[make_settlement_key(0)].state == TaskState.OVERDUE
    assert [d.key for d in frame.dispatches] == [make_settlement_key(1)]


def test_stale_timeout_is_discarded_on_success_and_rerun():
    """Ignore abandoned timers and prefer completion over a simultaneous timeout.

    :returns: None.
    :raises AssertionError: The observed schedule differs from the expected outcome.
    """
    scheduler = StepScheduler()
    scheduler.post_events(OPEN_TIME, LOCAL_WORKER, TaskSpec(make_settlement_key(0), timeout=DAY))
    scheduler.step_frame()
    scheduler.post_events(OPEN_TIME, ExecutionStarted(1), ExecutionFinished(1, 0))
    assert scheduler.step_frame().next_at is None
    scheduler.post_events(OPEN_TIME, TaskControl(make_settlement_key(0), ControlAction.FORCE_RERUN))
    assert scheduler.step_frame().dispatches[0].execution_id == 2
    scheduler.post_events(OPEN_TIME, ExecutionStarted(2))
    scheduler.post_events(OPEN_TIME + DAY, ExecutionFinished(2, 0))
    frames = scheduler.run_timeline()
    assert len(frames) == 2
    assert scheduler.executions[2].outcome == TaskState.SUCCESS


def test_timeout_then_worker_error():
    """Retry a balance load once and retain the worker's startup error.

    :returns: None.
    :raises AssertionError: Timeout handling loses or duplicates an attempt.
    """
    scheduler = StepScheduler()
    scheduler.post_events(CUTOFF, CASH_WORKER, TaskSpec(BALANCE, retries=1, timeout=MINUTE))
    scheduler.step_frame()
    scheduler.post_events(CUTOFF, ExecutionStarted(1), ExecutionStarted(1))
    scheduler.step_frame()
    frame = scheduler.step_frame()
    assert frame.at == CUTOFF + MINUTE
    assert "timed out" in frame.completed[0].error
    assert frame.dispatches[0].attempt == 2
    scheduler.post_events(frame.at, ExecutionFinished(2, error="The ledger is offline."))
    assert scheduler.step_frame().completed[0].outcome == TaskState.ERROR
    assert scheduler.tasks[BALANCE].result_id == 2


def test_operator_cancellation_and_stale_receipts():
    """Cancel a reserved load once and preserve the operator's final decision.

    :returns: None.
    :raises AssertionError: A stale message changes the ledger result.
    """
    scheduler = StepScheduler()
    scheduler.post_events(CUTOFF, CASH_WORKER, TaskSpec(BALANCE))
    scheduler.step_frame()
    scheduler.post_events(
        CUTOFF, ExecutionAccepted(1), ExecutionAccepted(1), TaskControl(BALANCE, ControlAction.SKIP)
    )
    assert "skip" in scheduler.step_frame().rejected[0]
    scheduler.post_events(CUTOFF, TaskControl(BALANCE, ControlAction.CANCEL))
    assert scheduler.step_frame().completed[0].outcome == TaskState.CANCELLED
    scheduler.post_events(
        CUTOFF,
        ExecutionFinished(99, 0),
        ExecutionFinished(1, 0),
        TaskControl(BALANCE, ControlAction.CANCEL),
    )
    assert len(scheduler.step_frame().rejected) == 2
    assert scheduler.tasks[BALANCE].state == TaskState.CANCELLED


@pytest.mark.parametrize("exit_code", [0, 3])
def test_balance_retry_opens_independent_execution(exit_code):
    """Run the exception report only if the retry leaves no successful balance.

    :param exit_code: Return code from the second ledger reconciliation.
    :returns: None.
    :raises AssertionError: A retry loses an attempt or triggers a premature report.
    """
    scheduler = StepScheduler()
    report = make_settlement_key("exceptions")
    scheduler.post_events(
        CUTOFF,
        CASH_WORKER,
        TaskSpec(BALANCE, expected_exit_codes=[0], retries=1, retry_delay=MINUTE),
        TaskSpec(report, TaskDependency(BALANCE, TaskState.FAILURE)),
    )
    scheduler.step_frame()
    ledger = scheduler.tasks[BALANCE]
    scheduler.post_events(CUTOFF, ExecutionStarted(1), ExecutionFinished(1, 2))
    first = scheduler.step_frame()
    assert not first.dispatches and ledger.phase == TaskState.WAIT_TIME
    assert ledger.state == TaskState.WAIT_TIME and ledger.result_id is None
    assert ledger.best_result.execution_id == 1
    assert scheduler.tasks[report].state == TaskState.WAIT_DEPENDENCY
    retry = scheduler.step_frame()
    retry_id = retry.dispatches[0].execution_id
    assert retry.dispatches[0].attempt == 2 and ledger.attempts == [1, retry_id]
    assert retry_id != scheduler.tasks[report].active_id
    scheduler.post_events(retry.at, ExecutionStarted(retry_id))
    scheduler.step_frame()
    assert ledger.state == TaskState.RUNNING and ledger.active_id == retry_id
    assert ledger.result_id is None and scheduler.tasks[report].state == TaskState.WAIT_DEPENDENCY
    scheduler.post_events(retry.at, ExecutionFinished(retry_id, exit_code))
    final = scheduler.step_frame()
    assert ledger.result_id == retry_id and ledger.active_id is None
    assert scheduler.executions[1].exit_code == 2
    assert scheduler.executions[retry_id].exit_code == exit_code
    assert ledger.state == (TaskState.SUCCESS if exit_code == 0 else TaskState.FAILURE)
    assert [e.key for e in final.dispatches] == ([report] if exit_code else [])


def test_restore_success_after_failed_refresh():
    """Keep the original bank statement when a requested reload fails.

    :returns: None.
    :raises AssertionError: A stale success escapes early or the failed reload overwrites it.
    """
    scheduler = StepScheduler()
    scheduler.post_events(CUTOFF, CASH_WORKER, TaskSpec(BALANCE, expected_exit_codes=[0]))
    scheduler.step_frame()
    scheduler.post_events(CUTOFF, ExecutionStarted(1), ExecutionFinished(1, 0))
    scheduler.step_frame()
    ledger = scheduler.tasks[BALANCE]
    scheduler.post_events(CUTOFF, TaskControl(BALANCE, ControlAction.FORCE_RERUN))
    scheduler.step_frame()
    assert ledger.state == TaskState.READY and ledger.result_id is None
    scheduler.post_events(CUTOFF, ExecutionStarted(2), ExecutionFinished(2, 9))
    frame = scheduler.step_frame()
    assert ledger.state == TaskState.SUCCESS and ledger.result_id == 1
    assert frame.completed[0].outcome == TaskState.FAILURE
    assert frame.changes[-1].after == TaskState.SUCCESS
    assert "best result remains Success" in frame.changes[-1].reason


def test_preserve_rejected_transfer_after_retry_error():
    """Send the bank rejection alert after a retry fails to start.

    :returns: None.
    :raises AssertionError: An infrastructure error hides a business failure or its evidence.
    """
    scheduler = StepScheduler()
    alert = make_settlement_key("rejection_report")
    scheduler.post_events(
        CUTOFF,
        CASH_WORKER,
        TaskSpec(BALANCE, expected_exit_codes=[0], retries=1),
        TaskSpec(alert, TaskDependency(BALANCE, TaskState.FAILURE)),
    )
    (initial,) = scheduler.step_frame().dispatches
    original = initial.execution_id
    scheduler.post_events(CUTOFF, ExecutionStarted(original), ExecutionFinished(original, 6))
    (retry,) = scheduler.step_frame().dispatches
    scheduler.post_events(
        CUTOFF + MINUTE, ExecutionFinished(retry.execution_id, error="Bank offline")
    )
    frame = scheduler.step_frame()
    ledger = scheduler.tasks[BALANCE]
    assert frame.completed[0].outcome == TaskState.ERROR
    assert ledger.state == TaskState.FAILURE and ledger.result_id == original
    (report,) = frame.dispatches
    assert report.key == alert and report.inputs[0].execution_id == original


@pytest.mark.parametrize(
    "stage, expected",
    [
        ("paused", TaskState.ERROR),
        ("queued", TaskState.ABOLISHED),
        ("assigned", TaskState.ERROR),
        ("running", TaskState.ERROR),
        ("returned", TaskState.FAILURE),
    ],
)
def test_close_superseded_import(stage, expected):
    """Close the old bank import after replacement without consuming a retry.

    :param stage: Point at which the replacement takes effect.
    :param expected: Outcome of the old execution after the frame settles.
    :returns: None.
    :raises AssertionError: The old attempt restarts, keeps its slot or loses its reason.
    """
    scheduler = StepScheduler()
    initial = TaskState.PAUSED if stage == "paused" else TaskState.INITIALIZED
    ledger = TaskSpec(BALANCE, initial_state=initial, expected_exit_codes=[0], retries=3)
    scheduler.post_events(CUTOFF, ledger)
    if stage != "queued":
        scheduler.post_events(CUTOFF, CASH_WORKER)
    scheduler.step_frame()
    if stage in ("running", "returned"):
        scheduler.post_events(CUTOFF, ExecutionStarted(1))
        scheduler.step_frame()
    scheduler.post_events(
        CUTOFF + MINUTE,
        TaskSpec(BALANCE, priority=9, initial_state=TaskState.PAUSED),
        ExecutionSuperseded(1),
        ExecutionSuperseded(1),
    )
    if stage == "returned":
        scheduler.post_events(CUTOFF + MINUTE, ExecutionFinished(1, 3))
    frame = scheduler.step_frame()
    (closed,) = frame.completed
    assert closed.outcome == expected and not frame.dispatches and not frame.rejected
    assert not any(frame.occupied.values()) and frame.next_at is None
    assert scheduler.versions[BALANCE][0].attempts == [1]
    assert scheduler.tasks[BALANCE].attempts == [2]
    if stage == "returned":
        assert closed.exit_code == 3 and closed.error is None
    else:
        assert "new task instance version" in closed.error
    scheduler.post_events(frame.at, ExecutionSuperseded(99))
    assert "99" in scheduler.step_frame().rejected[0]
