"""Exercise successive repairs of one historical valuation."""

from scenarios.cash_scenario import BALANCE, CASH_WORKER, CUTOFF, MINUTE
from seedrail_contracts.cascade_requests import CascadeBatch, RecoveryItem
from seedrail_contracts.task_definitions import TaskSpec, TaskState
from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted
from seedrail_scheduler.store.service_runtime import ServiceRuntime


def test_retain_retry_window(tmp_path):
    """Keep the round deadline after extending only its waiting retry.

    :param tmp_path: Private journal for the overnight settlement.
    :returns: None.
    :raises AssertionError: The next retry expires early or inherits a one-off extension.
    """
    db = tmp_path / "settlement.sqlite"
    first = CUTOFF + MINUTE
    late = CUTOFF + 2 * MINUTE
    repair_end = CUTOFF + 10 * MINUTE
    with ServiceRuntime(db) as engine:
        engine.commit_inputs(
            CUTOFF,
            TaskSpec(
                BALANCE,
                argv=("settle",),
                deadline=first,
                retries=2,
                retry_delay=MINUTE,
                expected_exit_codes=(0,),
            ),
        )
        engine.advance_before(late)
        assert engine.tasks[BALANCE].state == TaskState.OVERDUE
        repair = RecoveryItem(1, TaskState.OVERDUE, False, repair_end)
        engine.commit_inputs(late, CASH_WORKER, CascadeBatch("alice", "repair", "a", (repair,)))
        engine.commit_inputs(late, ExecutionStarted(2), ExecutionFinished(2, 1))
        retry = engine.executions[3]
        assert retry.deadline_override == repair_end
        extend = RecoveryItem(3, TaskState.WAIT_TIME, False, repair_end + MINUTE)
        engine.commit_inputs(late, CascadeBatch("alice", "extend", "b", (extend,)))
        assert engine.executions[3].deadline_override == repair_end + MINUTE
    with ServiceRuntime(db) as engine:
        engine.commit_inputs(late + MINUTE, CASH_WORKER)
        assert engine.executions[3].dispatch_seq == 1
        engine.commit_inputs(late + MINUTE, ExecutionStarted(3), ExecutionFinished(3, 1))
        assert engine.tasks[BALANCE].state == TaskState.WAIT_TIME
        assert engine.executions[4].deadline_override == repair_end
        engine.commit_inputs(late + 2 * MINUTE, CASH_WORKER)
        assert engine.make_order(engine.executions[4]).deadline == repair_end
