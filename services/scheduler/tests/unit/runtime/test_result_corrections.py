"""Exercise settlement corrections against the exact attempt the operator inspected."""

import pytest
from scenarios.cash_scenario import BALANCE, CASH_WORKER, CUTOFF, MINUTE
from seedrail_contracts.task_definitions import InstanceKey, TaskDependency, TaskSpec, TaskState
from seedrail_scheduler.domain.execution_records import (
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
)
from seedrail_scheduler.runtime.scheduler_core import StepScheduler


def make_confirmation(eid, state, count=0):
    """Bind a cash reconciliation to the latest observed external statement.

    :param eid: Observed attempt ID.
    :param state: Observed effective status.
    :param count: Correction number seen when checking the ledger.
    :returns: Command that must not confirm any later attempt or correction.
    """
    return TaskControl(
        BALANCE,
        "mark_as_success",
        0,
        expected_execution_id=eid,
        expected_state=state,
        expected_correction=count,
        reason="Reconciled with bank file 451.",
        principal="cash.desk",
    )


def test_correct_pending_balance_retry():
    """Settle an external bank file while the automatic retry waits for its slot.

    :returns: None.
    :raises AssertionError: A stale action runs, a timer survives or the ledger invents a result.
    """
    engine = StepScheduler()
    engine.post_events(
        CUTOFF,
        CASH_WORKER,
        TaskSpec(BALANCE, retries=1, retry_delay=MINUTE, expected_exit_codes=(0,)),
    )
    engine.step_frame()
    engine.post_events(
        CUTOFF,
        ExecutionStarted(1),
        ExecutionFinished(1, 2),
        make_confirmation(1, TaskState.FAILURE),
    )
    assert engine.step_frame().rejected
    engine.post_events(CUTOFF, make_confirmation(2, TaskState.WAIT_TIME))
    frame = engine.step_frame()
    assert not frame.completed and not frame.rejected
    ledger = engine.tasks[BALANCE]
    assert ledger.state == "ManuallySucceeded" and ledger.result_id == 2
    assert ledger.attempts == [1, 2] and ledger.retry_at is ledger.active_id is None
    assert engine.executions[1].outcome == "Failure"
    item = engine.executions[2]
    assert item.state == ledger.state and item.outcome is item.exit_code is item.started_at is None
    assert item.finished_at == CUTOFF and item.corrections[0].principal == "cash.desk"
    assert [event.topic for event in frame.notifications] == [
        "execution.status_changed",
        "instance.status_changed",
    ]
    assert not engine.advance_clock(CUTOFF + MINUTE)


def test_withdraw_manual_balance_confirmation():
    """Keep the original exit and the correction used to authorize a transfer.

    :returns: None.
    :raises AssertionError: Historical inputs mutate or a stale withdrawal affects the next decision.
    """
    engine = StepScheduler()
    transfer = InstanceKey("post_cash", CUTOFF.date())
    engine.post_events(
        CUTOFF,
        CASH_WORKER,
        TaskSpec(BALANCE, expected_exit_codes=(0,)),
        TaskSpec(transfer, depends=TaskDependency(BALANCE, "SuccessGroup")),
    )
    engine.step_frame()
    eid = engine.tasks[BALANCE].active_id
    engine.post_events(CUTOFF, ExecutionStarted(eid), ExecutionFinished(eid, 3))
    engine.step_frame()
    engine.post_events(CUTOFF + MINUTE, make_confirmation(eid, TaskState.FAILURE))
    sent = engine.step_frame().dispatches[0]
    assert sent.inputs[0].correction_count == 1
    revoke = TaskControl(
        BALANCE,
        "abolish",
        expected_execution_id=eid,
        expected_state=TaskState.MANUALLY_SUCCEEDED,
        expected_correction=1,
    )
    engine.post_events(
        CUTOFF + MINUTE, revoke, make_confirmation(eid, TaskState.ABOLISHED, 2), revoke
    )
    assert len(engine.step_frame().rejected) == 1
    entry = engine.executions[eid]
    assert entry.state == "ManuallySucceeded" and entry.outcome == "Failure"
    assert entry.finished_at == CUTOFF and entry.exit_code == 3
    assert len(entry.corrections) == 3 and sent.inputs[0].correction_count == 1


@pytest.mark.parametrize(
    "required", [[], ["Ready"], ["Invalid"], ["SuccessGroup"], "Interrupted", [1], 5]
)
def test_refuse_unsettled_conditions(required):
    """Reject an invalid condition before staging an overnight transfer.

    :param required: Empty, nonterminal or unknown release conditions.
    :returns: None.
    :raises AssertionError: An invalid release slips through validation.
    """
    with pytest.raises(ValueError, match="roll_balance"):
        TaskDependency(BALANCE, required)


def test_compare_effective_dependencies():
    """Compare command revisions without creating duplicates from reordered rules.

    :returns: None.
    :raises AssertionError: Equivalent outcomes invalidate the bank settlement definition.
    """
    assert TaskDependency(BALANCE, "SuccessGroup") == TaskDependency(
        BALANCE, ["ManuallySucceeded", "Success", "Success"]
    )
    assert TaskDependency(BALANCE, "FailureGroup") == TaskDependency(
        BALANCE, ["Error", "Overdue", "Failure", "Abolished"]
    )
    assert TaskDependency(BALANCE, "Failure") == TaskDependency(BALANCE, ["Failure"])
    assert TaskDependency(BALANCE, "Success") != TaskDependency(BALANCE)
    assert (
        len(
            {
                TaskDependency(BALANCE, "SuccessGroup"),
                TaskDependency(BALANCE, ["Success", "ManuallySucceeded"]),
            }
        )
        == 1
    )


def test_interrupt_unreconciled_cash_job():
    """Prevent interruptions from affecting other dispatches or stale waits.

    :returns: None.
    :raises AssertionError: Unconfirmed work is corrected or a stale stop takes effect.
    """
    engine = StepScheduler()
    interruption = TaskControl(BALANCE, "interrupt", expected_execution_id=1)
    engine.post_events(CUTOFF, CASH_WORKER, TaskSpec(BALANCE), interruption)
    assert engine.step_frame().rejected
    engine.post_events(CUTOFF, make_confirmation(1, TaskState.READY))
    assert engine.step_frame().rejected
    engine.post_events(CUTOFF, ExecutionStarted(1), interruption)
    assert engine.step_frame().completed[0].state == "Interrupted"
    engine.post_events(CUTOFF, TaskControl(BALANCE, "mark_as_success", reason=" "))
    assert engine.step_frame().rejected
    engine.post_events(CUTOFF, TaskControl(BALANCE, "force_rerun"))
    assert engine.step_frame().dispatches[0].execution_id == 2
    engine.post_events(CUTOFF, ExecutionStarted(2), interruption)
    assert engine.step_frame().rejected and engine.tasks[BALANCE].state == "Running"


@pytest.mark.parametrize("phase", ["Initialized", "Ready", "Paused", "Cancelled", "Skipped"])
def test_confirm_external_balance(phase):
    """Record an externally posted balance without dispatching the prepared payment.

    :param phase: State observed by the cash operations desk.
    :returns: None.
    :raises AssertionError: Confirmation invents a process or repeats the external posting.
    """
    engine = StepScheduler()
    initial = TaskState.PAUSED if phase == "Paused" else TaskState.INITIALIZED
    engine.post_events(CUTOFF, TaskSpec(BALANCE, initial_state=initial))
    if phase != "Initialized":
        engine.step_frame()
    if phase in ("Skipped", "Cancelled"):
        action = "cancel" if phase == "Cancelled" else "skip"
        engine.post_events(CUTOFF, TaskControl(BALANCE, action))
        engine.step_frame()
    engine.post_events(CUTOFF, CASH_WORKER, make_confirmation(1, TaskState(phase)))
    frame = engine.step_frame()
    assert not frame.rejected and not frame.dispatches and not frame.completed
    entry = engine.executions[1]
    assert entry.state == "ManuallySucceeded" and entry.started_at is None
    assert entry.outcome == (phase if phase in ("Skipped", "Cancelled") else None)
    engine.post_events(CUTOFF, make_confirmation(1, TaskState.MANUALLY_SUCCEEDED, 1))
    assert "already" in engine.step_frame().rejected[0]
    assert len(entry.corrections) == 1 and engine.tasks[BALANCE].attempts == [1]
