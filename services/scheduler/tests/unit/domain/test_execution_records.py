"""Check rejected worker declarations and inconsistent execution reports."""

import pytest
from scenarios.cash_scenario import BALANCE, CUTOFF
from scenarios.settlement_scenario import make_settlement_key
from seedrail_scheduler.domain.execution_records import (
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
    TaskExecution,
    TaskInstance,
    WorkerSnapshot,
)
from seedrail_scheduler.domain.task_definitions import TaskSpec, TaskState


def test_invalid_worker_messages():
    """Reject bad settlement inputs with the offending values in the message.

    :returns: None.
    :raises AssertionError: A diagnostic omits its business context.
    """
    with pytest.raises(ValueError, match="cash-desk.*capacity=-1"):
        WorkerSnapshot("cash-desk", -1)
    with pytest.raises(ValueError, match="time zone.*execution 41"):
        ExecutionStarted(41, CUTOFF.replace(tzinfo=None))
    with pytest.raises(ValueError, match="execution 41.*exit_code=0.*disconnected"):
        ExecutionFinished(41, exit_code=0, error="disconnected")
    with pytest.raises(ValueError, match="execution 42.*exit_code=None.*error=None"):
        ExecutionFinished(42)


def test_reject_ambiguous_rerun():
    """Keep the legacy rerun command from bypassing settlement checks.

    :returns: None.
    :raises AssertionError: The diagnostic loses the action or the ledger key.
    """
    with pytest.raises(ValueError, match="rerun.*roll_balance.*Mark as Ready.*Force Rerun"):
        TaskControl(BALANCE, "rerun")


@pytest.mark.parametrize(
    "later",
    [TaskState.FAILURE, TaskState.ERROR, TaskState.CANCELLED, TaskState.OVERDUE, TaskState.SUCCESS],
)
def test_preserve_best_balance_result(later):
    """Wait for a cash refresh to finish before selecting the latest success.

    :param later: Final outcome from a second reconciliation run.
    :returns: None.
    :raises AssertionError: The aggregate result points to the wrong execution.
    """
    ledger = TaskInstance(TaskSpec(BALANCE))
    original = TaskExecution(31, BALANCE, 1, "cash", CUTOFF, (), outcome=TaskState.SUCCESS)
    ledger.update_phase(TaskState.SUCCESS, original)
    ledger.update_phase(TaskState.RUNNING)
    assert ledger.state == TaskState.RUNNING and ledger.result_id is None
    assert ledger.best_result.execution_id == 31
    refresh = TaskExecution(42, BALANCE, 2, "cash", CUTOFF, (), outcome=later)
    ledger.update_phase(later, refresh)
    assert ledger.phase == later
    assert ledger.state == TaskState.SUCCESS
    assert ledger.result_id == (42 if later == TaskState.SUCCESS else 31)


@pytest.mark.parametrize(
    "first, later, expected",
    [
        (TaskState.FAILURE, TaskState.CANCELLED, TaskState.CANCELLED),
        (TaskState.CANCELLED, TaskState.ERROR, TaskState.CANCELLED),
        (TaskState.SKIPPED, TaskState.ABOLISHED, TaskState.SKIPPED),
        (TaskState.CANCELLED, TaskState.SKIPPED, TaskState.SKIPPED),
        (TaskState.SKIPPED, TaskState.CANCELLED, TaskState.CANCELLED),
        (TaskState.OVERDUE, TaskState.FAILURE, TaskState.FAILURE),
        (TaskState.ERROR, TaskState.OVERDUE, TaskState.OVERDUE),
        (TaskState.SKIPPED, TaskState.SUCCESS, TaskState.SUCCESS),
    ],
)
def test_rank_settlement_outcomes(first, later, expected):
    """Apply operator decisions and execution results in settlement order.

    :param first: Initial result of the balance import.
    :param later: Outcome after another request to reconcile the ledger.
    :param expected: Best terminal state after both requests have settled.
    :returns: None.
    :raises AssertionError: An active request exposes stale evidence or a tier loses priority.
    """
    ledger = TaskInstance(TaskSpec(BALANCE), first)
    for phase in (
        TaskState.WAIT_TIME,
        TaskState.WAIT_DEPENDENCY,
        TaskState.READY,
        TaskState.RUNNING,
    ):
        ledger.update_phase(phase)
        assert ledger.state == phase and ledger.result_id is None
    ledger.update_phase(later)
    assert ledger.state == expected


def test_reject_unrelated_or_pending_balances():
    """Reject open attempts and results from an unrelated settlement partition.

    :returns: None.
    :raises AssertionError: An invalid execution changes the cash balance result.
    """
    ledger = TaskInstance(TaskSpec(BALANCE))
    pending = TaskExecution(31, BALANCE, 1, "cash", CUTOFF, ())
    other = TaskExecution(
        42, make_settlement_key(3), 1, "cash", CUTOFF, (), outcome=TaskState.SUCCESS
    )
    for attempt in (pending, other):
        with pytest.raises(ValueError, match=f"execution {attempt.execution_id}.*roll_balance"):
            ledger.update_phase(TaskState.SUCCESS, attempt)
    assert ledger.state == ledger.phase == TaskState.INITIALIZED
    assert ledger.result_id is None
