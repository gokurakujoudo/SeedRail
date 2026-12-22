"""Check business notifications against the execution history, including automatic retries."""

from scenarios.pricing_scenario import EXCHANGE, LOCAL_WORKER, OPEN_TIME, send_events
from seedrail_contracts.task_definitions import TaskSpec, TaskState
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
)
from seedrail_scheduler.runtime.scheduler_core import StepScheduler


def test_report_immediate_retry():
    """Alert the desk to failure and retry without fabricating a terminal instance.

    :returns: None.
    :raises AssertionError: An intermediate transition disappears or names the wrong attempt.
    """
    desk = StepScheduler()
    send_events(
        desk, OPEN_TIME, LOCAL_WORKER, TaskSpec(EXCHANGE, retries=1, expected_exit_codes=[0])
    )
    send_events(desk, OPEN_TIME, ExecutionStarted(1))
    frame = send_events(desk, OPEN_TIME, ExecutionFinished(1, 2))
    assert [
        (e.action, e.execution_id, e.after)
        for e in frame.notifications
        if e.topic.startswith("instance")
    ] == [
        ("run_failed", 1, None),
        ("automatic_retry_started", 2, TaskState.WAIT_TIME),
        ("status_changed", 2, TaskState.READY),
    ]
    assert [
        (e.execution_id, e.before, e.after)
        for e in frame.notifications
        if e.topic.startswith("execution")
    ] == [
        (1, TaskState.RUNNING, TaskState.FAILURE),
        (2, None, TaskState.INITIALIZED),
        (2, TaskState.INITIALIZED, TaskState.WAIT_TIME),
        (2, TaskState.WAIT_TIME, TaskState.READY),
    ]
    assert frame.notifications[1].before == TaskState.RUNNING
    assert frame.notifications[1].outcome == TaskState.FAILURE
    assert frame.notifications[1].exit_code == 2
    assert desk.tasks[EXCHANGE].state == TaskState.READY


def test_preserve_withdrawn_prices():
    """Distinguish a failed correction from the earlier withdrawal visible to consumers.

    :returns: None.
    :raises AssertionError: A rerun overwrites the withdrawn result or invents a second failure.
    """
    desk = StepScheduler()
    send_events(desk, OPEN_TIME, LOCAL_WORKER, TaskSpec(EXCHANGE, expected_exit_codes=[0]))
    send_events(desk, OPEN_TIME, ExecutionStarted(1), ExecutionFinished(1, 0))
    withdrawn = send_events(desk, OPEN_TIME, TaskControl(EXCHANGE, ControlAction.ABOLISH))
    assert len(withdrawn.notifications) == 1 and withdrawn.notifications[0].execution_id is None
    send_events(desk, OPEN_TIME, TaskControl(EXCHANGE, ControlAction.FORCE_RERUN))
    end = send_events(desk, OPEN_TIME, ExecutionStarted(2), ExecutionFinished(2, 3))
    assert end.notifications[-1].after == TaskState.ABOLISHED
    assert end.notifications[-1].outcome == TaskState.FAILURE
    assert not send_events(desk, OPEN_TIME, ExecutionFinished(2, 3)).notifications


def test_report_failure_during_replacement():
    """Publish a genuine feed failure that beats a stop request during replacement.

    :returns: None.
    :raises AssertionError: A simultaneous revision conceals an actual process failure.
    """
    desk = StepScheduler()
    send_events(
        desk, OPEN_TIME, LOCAL_WORKER, TaskSpec(EXCHANGE, expected_exit_codes=[0], retries=1)
    )
    send_events(desk, OPEN_TIME, ExecutionStarted(1))
    frame = send_events(
        desk, OPEN_TIME, TaskSpec(EXCHANGE, argv=("new-feed",)), ExecutionFinished(1, 7)
    )
    assert frame.completed[0].outcome == TaskState.FAILURE
    assert [e.action for e in frame.notifications if e.action == "run_failed"] == ["run_failed"]
    assert not any(e.action == "automatic_retry_started" for e in frame.notifications)
