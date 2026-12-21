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
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    DependencyVerdict,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
)
from seedrail_scheduler.domain.task_definitions import TaskDependency, TaskSpec, TaskState
from seedrail_scheduler.runtime.scheduler_core import StepScheduler


def test_publish_prices_after_refresh():
    """Wait through a refresh and its retry before using the last successful price.

    :returns: None.
    :raises AssertionError: A refresh hides a successful price or rewrites published evidence.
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
    send_events(scheduler, OPEN_TIME, ExecutionFinished(2, 1))
    assert feed.state == TaskState.WAIT_TIME and feed.result_id is None
    assert scheduler.tasks[SNAPSHOT].state == TaskState.WAIT_DEPENDENCY

    retry = scheduler.step_frame()
    assert retry.at == OPEN_TIME + MINUTE
    assert list_dispatches(retry) == [EXCHANGE]
    retry_id = retry.dispatches[0].execution_id
    snapshot_id = scheduler.tasks[SNAPSHOT].active_id
    assert feed.attempts == [1, 2, retry_id]
    assert not send_events(scheduler, retry.at, ExecutionStarted(retry_id)).dispatches
    assert feed.state == TaskState.RUNNING
    released = send_events(scheduler, retry.at, ExecutionFinished(retry_id, 2))
    assert feed.state == TaskState.SUCCESS and feed.result_id == 1
    assert list_dispatches(released) == [SNAPSHOT]
    assert released.dispatches[0].inputs[0].execution_id == 1
    assert [scheduler.executions[i].exit_code for i in feed.attempts] == [0, 1, 2]
    send_events(
        scheduler, retry.at, ExecutionStarted(snapshot_id), ExecutionFinished(snapshot_id, 0)
    )
    reload = send_events(scheduler, retry.at, TaskControl(EXCHANGE, ControlAction.FORCE_RERUN))
    reload_id = reload.dispatches[0].execution_id
    send_events(scheduler, retry.at, ExecutionStarted(reload_id), ExecutionFinished(reload_id, 0))
    assert feed.result_id == reload_id
    assert scheduler.executions[snapshot_id].inputs[0].execution_id == 1
    assert scheduler.get_next_time() is None
