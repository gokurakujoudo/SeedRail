"""Check valuation evidence when a desk asks for another position import."""

from scenarios.pricing_scenario import (
    EXCHANGE,
    LOCAL_WORKER,
    MINUTE,
    OPEN_TIME,
    SNAPSHOT,
    list_dispatches,
    send_events,
)
from seedrail_contracts.task_definitions import TaskDependency, TaskSpec, TaskState
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    DependencyVerdict,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
)
from seedrail_scheduler.runtime.scheduler_core import StepScheduler


def test_publish_prices_after_refresh():
    """Block the valuation until the latest price import succeeds.

    :returns: None.
    :raises AssertionError: A refresh reuses an obsolete price or rewrites published evidence.
    """
    scheduler = StepScheduler()
    send_events(
        scheduler,
        OPEN_TIME,
        LOCAL_WORKER,
        TaskSpec(EXCHANGE, expected_exit_codes=[0], retries=1, retry_delay=MINUTE),
    )
    feed = scheduler.tasks[EXCHANGE]
    send_events(scheduler, OPEN_TIME, ExecutionStarted(1), ExecutionFinished(1, 0))
    refresh = send_events(scheduler, OPEN_TIME, TaskControl(EXCHANGE, ControlAction.FORCE_RERUN))
    assert list_dispatches(refresh) == [EXCHANGE]
    assert feed.state == TaskState.READY and feed.result_id is None

    report = send_events(
        scheduler, OPEN_TIME, ExecutionStarted(2), TaskSpec(SNAPSHOT, TaskDependency(EXCHANGE))
    )
    assert feed.state == TaskState.RUNNING and feed.active_id == 2
    assert not report.dispatches
    assert report.evaluations[SNAPSHOT].verdict == DependencyVerdict.WAITING
    assert report.evaluations[SNAPSHOT].evidence[0].execution_id is None
    released = send_events(scheduler, OPEN_TIME, ExecutionFinished(2, 1))
    snapshot_id = scheduler.tasks[SNAPSHOT].active_id
    assert feed.attempts == [1, 2] and scheduler.get_next_time() is None
    assert feed.state == TaskState.FAILURE and feed.result_id == 2
    assert not released.dispatches and scheduler.tasks[SNAPSHOT].state == TaskState.WAIT_DEPENDENCY
    assert [scheduler.executions[i].exit_code for i in feed.attempts] == [0, 1]
    reload = send_events(scheduler, released.at, TaskControl(EXCHANGE, ControlAction.FORCE_RERUN))
    reload_id = reload.dispatches[0].execution_id
    send_events(
        scheduler, released.at, ExecutionStarted(reload_id), ExecutionFinished(reload_id, 0)
    )
    assert feed.result_id == reload_id
    assert scheduler.executions[snapshot_id].inputs[0].execution_id == reload_id
    send_events(
        scheduler, released.at, ExecutionStarted(snapshot_id), ExecutionFinished(snapshot_id, 0)
    )
    assert scheduler.get_next_time() is None
