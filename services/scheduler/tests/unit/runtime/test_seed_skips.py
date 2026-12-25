"""Check skipped market releases, dependency evidence and manual corrections."""

from dataclasses import replace

import pytest
from scenarios.pricing_scenario import (
    EXCHANGE,
    LOCAL_WORKER,
    MINUTE,
    OPEN_TIME,
    SNAPSHOT,
    VENDOR,
    send_events,
)
from seedrail_contracts.task_definitions import TaskDependency, TaskSpec, TaskState
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
)
from seedrail_scheduler.runtime.scheduler_core import StepScheduler


def test_skip_weekly_prices():
    """Let normal publication proceed while strict confirmation waits.

    :returns: None.
    :raises AssertionError: A skipped execution starts or loses its evidence.
    """
    scheduler = StepScheduler()
    weekly = TaskSpec(
        EXCHANGE,
        skip_when=True,
        initial_state=TaskState.PAUSED,
        not_before=OPEN_TIME + MINUTE,
        retries=1,
        expected_exit_codes=[0],
    )
    frame = send_events(
        scheduler,
        OPEN_TIME,
        LOCAL_WORKER,
        weekly,
        TaskSpec(SNAPSHOT, TaskDependency(EXCHANGE)),
        TaskSpec(VENDOR, TaskDependency(EXCHANGE, TaskState.SUCCESS)),
    )
    (skipped,) = frame.completed
    assert skipped.outcome == TaskState.SKIPPED and skipped.worker is None
    assert skipped.finished_at == OPEN_TIME and skipped.started_at is None
    assert scheduler.tasks[EXCHANGE].active_id is None and frame.next_at is None
    assert scheduler.tasks[EXCHANGE].state == TaskState.SKIPPED
    assert scheduler.tasks[VENDOR].state == TaskState.WAIT_DEPENDENCY
    (job,) = frame.dispatches
    assert job.key == SNAPSHOT and job.inputs[0].execution_id == skipped.execution_id
    events = [event for event in frame.notifications if event.key == EXCHANGE]
    assert [event.after for event in events][-2:] == [TaskState.SKIPPED, TaskState.SKIPPED]
    assert all(event.after != TaskState.PAUSED for event in events)
    assert "skip_when" in events[-1].reason
    assert not send_events(scheduler, OPEN_TIME, weekly).completed
    (rerun,) = send_events(
        scheduler, OPEN_TIME, TaskControl(EXCHANGE, ControlAction.FORCE_RERUN)
    ).dispatches
    assert rerun.attempt == 2
    send_events(
        scheduler,
        OPEN_TIME,
        ExecutionStarted(rerun.execution_id),
        ExecutionFinished(rerun.execution_id, 1),
    )
    assert scheduler.get_next_time() is None
    assert scheduler.tasks[EXCHANGE].state == TaskState.FAILURE
    assert scheduler.tasks[EXCHANGE].result_id == rerun.execution_id
    (retry,) = send_events(
        scheduler, OPEN_TIME + MINUTE, TaskControl(EXCHANGE, ControlAction.FORCE_RERUN)
    ).dispatches
    assert retry.attempt == 3 and retry.manual_action == ControlAction.FORCE_RERUN
    (follow,) = send_events(
        scheduler,
        OPEN_TIME + MINUTE,
        ExecutionStarted(retry.execution_id),
        ExecutionFinished(retry.execution_id, 0),
    ).dispatches
    assert follow.key == VENDOR and follow.inputs[0].execution_id == retry.execution_id
    assert job.inputs[0].state == TaskState.SKIPPED


def test_replace_closed_market():
    """Use the corrected holiday calendar while retaining the prior successful job.

    :returns: None.
    :raises AssertionError: The skipped release borrows its predecessor's success.
    """
    scheduler = StepScheduler()
    regular = TaskSpec(EXCHANGE)
    (job,) = send_events(scheduler, OPEN_TIME, LOCAL_WORKER, regular).dispatches
    send_events(
        scheduler,
        OPEN_TIME,
        ExecutionStarted(job.execution_id),
        ExecutionFinished(job.execution_id, 0),
    )
    (skipped,) = send_events(scheduler, OPEN_TIME, replace(regular, skip_when=True)).completed
    assert skipped.task_instance_version == 1 and skipped.outcome == TaskState.SKIPPED
    assert scheduler.tasks[EXCHANGE].state == TaskState.SKIPPED
    assert scheduler.tasks[EXCHANGE].result_id == skipped.execution_id
    assert scheduler.executions[job.execution_id].outcome == TaskState.SUCCESS
    with pytest.raises(ValueError, match="skip_when"):
        replace(regular, skip_when="False")
