"""Exercise worker reports and exit code policies during overnight cash settlement."""

from datetime import timedelta

import pytest
from scenarios.cash_scenario import BALANCE, CASH_WORKER, CUTOFF, MINUTE
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    DispatchExpired,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
)
from seedrail_scheduler.domain.task_definitions import TaskSpec, TaskState
from seedrail_scheduler.runtime.scheduler_core import StepScheduler


def test_inconsistent_worker_reports():
    """Keep the cash slot reserved when the worker sends impossible timestamps.

    :returns: None.
    :raises AssertionError: An invalid report changes the reservation or history.
    """
    scheduler = StepScheduler()
    scheduler.post_events(CUTOFF, CASH_WORKER, TaskSpec(BALANCE, deadline=CUTOFF))
    scheduler.step_frame()
    scheduler.post_events(
        CUTOFF,
        ExecutionStarted(1, CUTOFF - MINUTE),
        ExecutionStarted(1, CUTOFF + MINUTE),
        ExecutionFinished(1, 0),
        DispatchExpired(1),
    )
    frame = scheduler.step_frame()
    assert len(frame.rejected) == 4
    assert all("execution 1" in message.lower() for message in frame.rejected)
    assert str(CUTOFF - MINUTE) in frame.rejected[0]
    assert str(CUTOFF + MINUTE) in frame.rejected[1]
    assert "exit code 0" in frame.rejected[2]
    assert str(CUTOFF) in frame.rejected[3]
    assert frame.occupied == {"cash-desk": 1}
    assert scheduler.executions[1].started_at is None


@pytest.mark.parametrize("on_time", [True, False])
def test_start_report_at_expiry(on_time):
    """Reconcile a late process without ever dispatching a second cash transfer.

    :param on_time: Whether the worker started exactly at the cutoff.
    :returns: None.
    :raises AssertionError: The scheduler loses a running transfer or misreports lateness.
    """
    scheduler = StepScheduler()
    scheduler.post_events(CUTOFF, CASH_WORKER, TaskSpec(BALANCE, deadline=CUTOFF))
    scheduler.step_frame()
    arrival = CUTOFF + timedelta.resolution
    scheduler.post_events(arrival, ExecutionStarted(1, CUTOFF if on_time else arrival))
    frame = scheduler.step_frame()
    assert scheduler.tasks[BALANCE].state == TaskState.RUNNING
    assert not frame.dispatches and not frame.rejected
    assert frame.reconcile == ([] if on_time else [1])
    if on_time:
        assert not frame.warnings
    else:
        assert str(arrival) in frame.warnings[0] and str(CUTOFF) in frame.warnings[0]
    scheduler.post_events(arrival + MINUTE, ExecutionFinished(1, 0))
    assert scheduler.step_frame().completed[0].outcome == TaskState.SUCCESS


@pytest.mark.parametrize(
    "codes, report, outcome",
    [
        (None, ExecutionFinished(1, 7), TaskState.SUCCESS),
        ([], ExecutionFinished(1, 5), TaskState.SUCCESS),
        ([0, 2], ExecutionFinished(1, 2), TaskState.SUCCESS),
        ([2], ExecutionFinished(1, 0), TaskState.FAILURE),
        ([0], ExecutionFinished(1, 2), TaskState.FAILURE),
        (None, ExecutionFinished(1, error="Lost bank connection"), TaskState.ERROR),
    ],
)
def test_reopen_settlement_after_report(codes, report, outcome):
    """Reconcile a corrected bank statement after any worker result.

    :param codes: Exit codes the bank considers a valid import.
    :param report: Worker response for the original statement.
    :param outcome: Expected state before an operator requests a new import.
    :returns: None.
    :raises AssertionError: The policy is ignored or the rerun loses the original record.
    """
    scheduler = StepScheduler()
    scheduler.post_events(CUTOFF, CASH_WORKER, TaskSpec(BALANCE, expected_exit_codes=codes))
    scheduler.step_frame()
    scheduler.post_events(CUTOFF, ExecutionStarted(1), report)
    (original,) = scheduler.step_frame().completed
    assert scheduler.tasks[BALANCE].state == outcome and original.exit_code == report.exit_code
    scheduler.post_events(CUTOFF, TaskControl(BALANCE, ControlAction.FORCE_RERUN))
    (rerun,) = scheduler.step_frame().dispatches
    assert rerun.execution_id == 2 and rerun.state == TaskState.READY
    assert scheduler.executions[1] == original and scheduler.tasks[BALANCE].result_id is None


@pytest.mark.parametrize("seconds, outcome", [(60, TaskState.SUCCESS), (61, TaskState.ERROR)])
def test_check_delayed_exit(seconds, outcome):
    """Evaluate a bank response delivered together with a delayed start report.

    :param seconds: Time from actual process start to the reported exit.
    :param outcome: Expected result at the inclusive timeout or just after it.
    :returns: None.
    :raises AssertionError: A late result succeeds or the attempt closes twice.
    """
    scheduler = StepScheduler()
    scheduler.post_events(CUTOFF, CASH_WORKER, TaskSpec(BALANCE, timeout=MINUTE))
    scheduler.step_frame()
    scheduler.post_events(
        CUTOFF + timedelta(seconds=seconds), ExecutionStarted(1, CUTOFF), ExecutionFinished(1, 9)
    )
    (closed,) = scheduler.step_frame().completed
    assert closed.exit_code == 9 and closed.outcome == outcome
    assert scheduler.get_next_time() is None
