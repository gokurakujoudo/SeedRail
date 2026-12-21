"""Follow the cash balance from Friday through Monday."""

from datetime import timedelta

from scenarios.cash_scenario import BALANCE, CASH_WORKER, CUTOFF
from seedrail_scheduler.domain.execution_records import (
    ExecutionFinished,
    ExecutionStarted,
)
from seedrail_scheduler.domain.task_definitions import InstanceKey, TaskDependency, TaskSpec
from seedrail_scheduler.runtime.scheduler_core import StepScheduler


def test_daily_balance_chain_from_opening_ledger():
    """Replay a weekend balance carry starting from Friday's opening ledger.

    :returns: None.
    :raises AssertionError: The chain skips a day or uses another desk's result.
    """
    keys = [
        InstanceKey("settlement", "roll_balance", CUTOFF.date() - timedelta(days=i), {"desk": "FX"})
        for i in (3, 2, 1, 0)
    ]
    scheduler = StepScheduler()
    for parent, child in zip(keys[:-1], keys[1:], strict=True):
        scheduler.post_events(CUTOFF, TaskSpec(child, TaskDependency(parent)))
    scheduler.post_events(CUTOFF, CASH_WORKER)
    assert not scheduler.step_frame().dispatches
    scheduler.post_events(CUTOFF, TaskSpec(keys[0]))
    previous_id = None
    for key in keys:
        (execution,) = scheduler.step_frame().dispatches
        assert execution.key == key
        if previous_id is not None:
            assert execution.inputs[0].execution_id == previous_id
        previous_id = execution.execution_id
        scheduler.post_events(
            CUTOFF, ExecutionStarted(previous_id), ExecutionFinished(previous_id, 0)
        )
    assert scheduler.step_frame().completed[0].key == BALANCE
    assert scheduler.get_next_time() is None
