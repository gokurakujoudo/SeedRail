"""Exercise both manual entry points during a late valuation correction."""

from scenarios.pricing_scenario import (
    EXCHANGE,
    MINUTE,
    MONDAY,
    OPEN_TIME,
    SNAPSHOT,
    list_dispatches,
    send_events,
)
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
    WorkerSnapshot,
)
from seedrail_scheduler.domain.task_definitions import (
    InstanceKey,
    TaskDependency,
    TaskSpec,
    TaskState,
)
from seedrail_scheduler.runtime.scheduler_core import StepScheduler


def test_correct_snapshot_after_market_close():
    """Run a snapshot with missing prices, stop it, then release publication after a forced rerun.

    :returns: None.
    :raises AssertionError: A duplicate execution or stale report affects publication.
    """
    scheduler = StepScheduler()
    source = TaskSpec(
        SNAPSHOT,
        TaskDependency(EXCHANGE),
        not_before=OPEN_TIME + MINUTE,
        deadline=OPEN_TIME + 2 * MINUTE,
        tags={"pricing"},
    )
    publication = InstanceKey("pricing", "release_fund_prices", MONDAY)
    release = TaskSpec(publication, TaskDependency(SNAPSHOT, TaskState.SUCCESS))
    pricing = WorkerSnapshot("pricing", 1, {"pricing"})
    mark = TaskControl(SNAPSHOT, ControlAction.MARK_AS_READY)
    force = TaskControl(SNAPSHOT, ControlAction.FORCE_RERUN)
    stop = TaskControl(SNAPSHOT, ControlAction.CANCEL)
    send_events(scheduler, OPEN_TIME, source, release, pricing)
    first = send_events(scheduler, OPEN_TIME, mark)
    assert list_dispatches(first) == [SNAPSHOT] and first.dispatches[0].inputs == ()
    send_events(scheduler, OPEN_TIME, ExecutionStarted(1))
    late = OPEN_TIME + 5 * MINUTE
    scheduler.post_events(late, force)
    blocked = scheduler.step_frame()
    assert "Stop execution 1" in blocked.rejected[0]
    assert scheduler.tasks[SNAPSHOT].attempts == [1]
    cancelled = send_events(scheduler, late, stop, WorkerSnapshot("pricing", 1, online=False))
    assert cancelled.completed[0].outcome == TaskState.CANCELLED
    queued = send_events(scheduler, late, force)
    assert not queued.dispatches and not queued.reconcile
    task = scheduler.tasks[SNAPSHOT]
    assert task.state == TaskState.READY and task.active_id == 2
    assert scheduler.tasks[publication].state == TaskState.WAIT_DEPENDENCY
    assert EXCHANGE not in scheduler.tasks
    assigned = send_events(scheduler, late + MINUTE, pricing, ExecutionFinished(1, 0))
    assert list_dispatches(assigned) == [SNAPSHOT]
    assert assigned.dispatches[0].execution_id == 2
    assert assigned.dispatches[0].inputs == ()
    started = send_events(scheduler, late + MINUTE, ExecutionStarted(2))
    assert not started.warnings and not started.reconcile
    output = send_events(scheduler, late + MINUTE, ExecutionFinished(2, 0))
    assert list_dispatches(output) == [publication]
    assert output.dispatches[0].inputs[0].execution_id == 2
    send_events(scheduler, late + MINUTE, ExecutionStarted(3), ExecutionFinished(3, 0))
    assert task.attempts == [1, 2] and task.result_id == 2
    assert scheduler.executions[1].outcome == TaskState.CANCELLED
    assert scheduler.tasks[publication].state == TaskState.SUCCESS
    assert scheduler.get_next_time() is None
