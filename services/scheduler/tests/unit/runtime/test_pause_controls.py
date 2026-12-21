"""Exercise desk holds on first settlements and on automatic retries."""

from datetime import timedelta

import pytest
from scenarios.cash_scenario import BALANCE, CASH_WORKER, CUTOFF, MINUTE
from scenarios.settlement_scenario import make_settlement_key
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
)
from seedrail_scheduler.domain.task_definitions import TaskDependency, TaskSpec, TaskState
from seedrail_scheduler.runtime.scheduler_core import StepScheduler

PAUSE = TaskControl(BALANCE, ControlAction.PAUSE)
RESUME = TaskControl(BALANCE, ControlAction.RESUME)
MARK = TaskControl(BALANCE, ControlAction.MARK_AS_READY)
FORCE = TaskControl(BALANCE, ControlAction.FORCE_RERUN)


@pytest.mark.parametrize("seed_paused", [False, True])
def test_hold_initial_reconciliation(seed_paused):
    """Hold the daily ledger through the cutoff without allocating a second attempt.

    :param seed_paused: Seed directly on hold or pause before the first evaluation.
    :returns: None.
    :raises AssertionError: The held import expires, dispatches or changes identity.
    """
    scheduler = StepScheduler()
    initial = TaskState.PAUSED if seed_paused else TaskState.INITIALIZED
    spec = TaskSpec(BALANCE, initial_state=initial, deadline=CUTOFF + MINUTE)
    scheduler.post_events(CUTOFF, CASH_WORKER, spec)
    if not seed_paused:
        scheduler.post_events(CUTOFF, PAUSE)
    first = scheduler.step_frame()
    task = scheduler.tasks[BALANCE]
    assert not first.rejected and not first.dispatches and first.next_at is None
    assert task.state == scheduler.executions[1].state == TaskState.PAUSED
    assert task.active_id == 1 and first.occupied["cash-desk"] == 0
    scheduler.post_events(CUTOFF, spec, PAUSE, FORCE)
    assert len(scheduler.step_frame().rejected) == 2
    assert not scheduler.advance_clock(CUTOFF + 2 * MINUTE)
    scheduler.post_events(scheduler.now, RESUME)
    resumed = scheduler.step_frame()
    assert [c.after for c in resumed.changes] == [TaskState.WAIT_TIME, TaskState.OVERDUE]
    assert resumed.completed[0].execution_id == 1 and task.attempts == [1]


@pytest.mark.parametrize(
    "action, expected",
    [
        (ControlAction.CANCEL, TaskState.CANCELLED),
        (ControlAction.SKIP, TaskState.SKIPPED),
        (ControlAction.MARK_AS_READY, TaskState.READY),
    ],
)
def test_resolve_paused_transfer(action, expected):
    """Resolve a transfer after the bank missed its original delivery window.

    :param action: Desk override after cutoff.
    :param expected: State of the original execution after the action.
    :returns: None.
    :raises AssertionError: A hold changes the cutoff bypass or creates an extra attempt.
    """
    scheduler = StepScheduler()
    source = TaskDependency(make_settlement_key("unavailable_bank"))
    spec = TaskSpec(BALANCE, source, deadline=CUTOFF, initial_state=TaskState.PAUSED)
    scheduler.post_events(CUTOFF, CASH_WORKER, spec)
    scheduler.step_frame()
    scheduler.post_events(CUTOFF + MINUTE, TaskControl(BALANCE, action))
    result = scheduler.step_frame()
    assert not result.rejected and scheduler.tasks[BALANCE].attempts == [1]
    assert scheduler.executions[1].state == expected
    if action == ControlAction.MARK_AS_READY:
        assert result.dispatches[0].execution_id == 1 and not result.completed
    else:
        assert result.completed[0].outcome == expected and not result.dispatches


def test_resume_bank_window():
    """Restore an opening timer and pause again while awaiting a statement.

    :returns: None.
    :raises AssertionError: A stale timer fires twice or the desk loses the original delay.
    """
    scheduler = StepScheduler()
    due = CUTOFF + 3 * MINUTE
    bank = make_settlement_key("bank")
    spec = TaskSpec(BALANCE, TaskDependency(bank), not_before=due, deadline=due + MINUTE)
    scheduler.post_events(CUTOFF, spec)
    scheduler.post_events(CUTOFF + MINUTE, PAUSE)
    scheduler.post_events(CUTOFF + 2 * MINUTE, RESUME)
    scheduler.step_frame()
    scheduler.step_frame()
    assert scheduler.tasks[BALANCE].state == TaskState.PAUSED
    assert scheduler.step_frame().next_at == due
    arrival = scheduler.step_frame()
    assert len(arrival.events) == 1
    assert scheduler.tasks[BALANCE].state == TaskState.WAIT_DEPENDENCY
    scheduler.post_events(due, PAUSE)
    assert scheduler.step_frame().next_at is None
    scheduler.post_events(due, RESUME)
    assert scheduler.step_frame().next_at == due + MINUTE + timedelta.resolution
    assert scheduler.tasks[BALANCE].state == TaskState.WAIT_DEPENDENCY
    assert scheduler.step_frame().completed[0].state == TaskState.OVERDUE


@pytest.mark.parametrize("delay", [1, 4])
def test_preserve_retry_time(delay):
    """Resume an automatic retry before or after its original scheduled start.

    :param delay: Minutes between the failed transfer and the resume request.
    :returns: None.
    :raises AssertionError: The retry loses its identity, time, budget or dispatch slot.
    """
    scheduler = StepScheduler()
    spec = TaskSpec(BALANCE, expected_exit_codes=[0], retries=1, retry_delay=3 * MINUTE)
    scheduler.post_events(CUTOFF, CASH_WORKER, spec)
    scheduler.step_frame()
    scheduler.post_events(CUTOFF, ExecutionStarted(1), ExecutionFinished(1, 4), PAUSE)
    held = scheduler.step_frame()
    ledger = scheduler.tasks[BALANCE]
    due = CUTOFF + 3 * MINUTE
    assert held.next_at is None and ledger.retry_at == due
    assert ledger.state == TaskState.PAUSED and ledger.result_id is None
    scheduler.post_events(CUTOFF + delay * MINUTE, RESUME)
    frame = scheduler.step_frame()
    assert frame.changes[0].after == TaskState.WAIT_TIME
    if delay < 3:
        assert not frame.dispatches and frame.next_at == due
        frame = scheduler.step_frame()
    assert frame.at == max(CUTOFF + delay * MINUTE, due)
    assert frame.dispatches[0].execution_id == 2 and ledger.retries_used == 1
    scheduler.post_events(frame.at, PAUSE, RESUME)
    assert len(scheduler.step_frame().rejected) == 2
    scheduler.post_events(frame.at, ExecutionStarted(2), PAUSE)
    assert "Running" in scheduler.step_frame().rejected[0]
    scheduler.post_events(frame.at, ExecutionFinished(2, 0), PAUSE)
    assert "Success" in scheduler.step_frame().rejected[0]
    assert ledger.state == TaskState.SUCCESS and ledger.attempts == [1, 2]
