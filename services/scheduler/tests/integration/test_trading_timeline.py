"""Replay pricing feeds, a market snapshot and a single-source alert."""

from datetime import timedelta
from itertools import permutations

import pytest
from scenarios.pricing_scenario import (
    ALERT,
    EXCHANGE,
    FRIDAY,
    LOCAL_WORKER,
    MINUTE,
    OPEN_TIME,
    SNAPSHOT,
    VENDOR,
    build_feed_timeline,
    list_dispatches,
    send_events,
)
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    DependencyVerdict,
    ExecutionAccepted,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
)
from seedrail_scheduler.domain.task_definitions import (
    InstanceKey,
    TaskDependency,
    TaskSpec,
    TaskState,
)
from seedrail_scheduler.runtime.scheduler_core import StepScheduler


@pytest.mark.parametrize("vendor_exit_code", [0, 1])
def test_any_and_exact_timeline(vendor_exit_code):
    """Publish on the first price feed and alert only if the other fails.

    :param vendor_exit_code: Exit status of the vendor feed.
    :returns: None.
    :raises AssertionError: The observed schedule differs from the expected outcome.
    """
    scheduler = StepScheduler()
    frame = send_events(scheduler, OPEN_TIME, LOCAL_WORKER, *build_feed_timeline())
    assert list_dispatches(frame) == [EXCHANGE, VENDOR]
    assert frame.occupied == {"local": 2}
    assert scheduler.tasks[EXCHANGE].state == TaskState.READY
    send_events(
        scheduler,
        OPEN_TIME,
        ExecutionAccepted(1),
        ExecutionAccepted(1),
        ExecutionStarted(1),
        ExecutionStarted(2),
    )
    assert scheduler.tasks[EXCHANGE].state == TaskState.RUNNING
    frame = send_events(scheduler, OPEN_TIME + MINUTE, ExecutionFinished(1, 0))
    assert list_dispatches(frame) == [SNAPSHOT]
    assert frame.dispatches[0].inputs[0].execution_id == 1
    assert scheduler.tasks[ALERT].decision.verdict == DependencyVerdict.WAITING
    frame = send_events(scheduler, OPEN_TIME + 3 * MINUTE, ExecutionFinished(2, vendor_exit_code))
    assert list_dispatches(frame) == ([ALERT] if vendor_exit_code else [])
    if not vendor_exit_code:
        assert scheduler.tasks[ALERT].state == TaskState.WAIT_DEPENDENCY
        assert scheduler.tasks[ALERT].decision.verdict == DependencyVerdict.IMPOSSIBLE
    else:
        assert [e.execution_id for e in frame.dispatches[0].inputs] == [1, 2]


def test_same_time_collects_inputs_before_decisions():
    """Prevent a false single-source alert when two feeds succeed together.

    :returns: None.
    :raises AssertionError: The observed schedule differs from the expected outcome.
    """
    traces = []
    for sequence in permutations([ExecutionFinished(1, 0), ExecutionFinished(2, 0)]):
        scheduler = StepScheduler()
        send_events(scheduler, OPEN_TIME, LOCAL_WORKER, *build_feed_timeline())
        send_events(scheduler, OPEN_TIME, ExecutionStarted(1), ExecutionStarted(2))
        for event in sequence:
            scheduler.post_events(OPEN_TIME + MINUTE, event)
        frames = scheduler.run_timeline()
        assert len(frames) == 1
        frame = frames[0]
        assert list_dispatches(frame) == [SNAPSHOT]
        assert frame.evaluations[ALERT].verdict == DependencyVerdict.IMPOSSIBLE
        traces.append((frame.dispatches, frame.evaluations))
    assert traces[0] == traces[1]


@pytest.mark.parametrize("recover", [True, False])
def test_wait_after_retry_exhaustion(recover):
    """Recover a Friday holdings failure before the Monday report cutoff.

    :param recover: Whether the operator reruns the load before the deadline.
    :returns: None.
    :raises AssertionError: The observed schedule differs from the expected outcome.
    """
    scheduler = StepScheduler()
    upstream = InstanceKey("holdings", "load", FRIDAY, {"portfolio": "A"})
    report = TaskSpec(SNAPSHOT, TaskDependency(upstream), deadline=OPEN_TIME + 60 * MINUTE)
    send_events(
        scheduler,
        OPEN_TIME,
        LOCAL_WORKER,
        report,
        TaskSpec(upstream, retries=1, retry_delay=5 * MINUTE),
    )
    send_events(scheduler, OPEN_TIME, ExecutionStarted(1), ExecutionFinished(1, 1))
    task = scheduler.tasks[SNAPSHOT]
    assert task.decision.verdict == DependencyVerdict.WAITING
    assert scheduler.get_next_time() == OPEN_TIME + 5 * MINUTE
    assert not scheduler.advance_clock(OPEN_TIME + 5 * MINUTE - timedelta.resolution)
    frame = scheduler.step_frame()
    assert frame.at == OPEN_TIME + 5 * MINUTE
    assert list_dispatches(frame) == [upstream]
    assert frame.dispatches[0].execution_id == 2
    send_events(scheduler, frame.at, ExecutionStarted(2), ExecutionFinished(2, 1))
    assert task.state == TaskState.WAIT_DEPENDENCY
    assert task.decision.verdict == DependencyVerdict.IMPOSSIBLE
    assert task.decision.evidence[0].key == upstream
    assert task.decision.evidence[0].execution_id == 2
    assert "load" in task.decision.reason and "Failure" in task.decision.reason
    frame = send_events(
        scheduler,
        OPEN_TIME + 6 * MINUTE,
        TaskSpec(VENDOR, not_before=OPEN_TIME + 90 * MINUTE),
        ExecutionFinished(1, 0),
    )
    assert SNAPSHOT not in frame.evaluations
    assert scheduler.executions[1].exit_code == 1
    at = OPEN_TIME + (20 if recover else 65) * MINUTE
    if not recover:
        scheduler.advance_clock(OPEN_TIME + 61 * MINUTE)
        assert task.state == TaskState.OVERDUE
    frame = send_events(scheduler, at, TaskControl(upstream, ControlAction.FORCE_RERUN))
    assert list_dispatches(frame) == [upstream]
    frame = send_events(
        scheduler, at, ExecutionStarted(3), ExecutionFinished(3, 0), ExecutionFinished(3, 0)
    )
    if recover:
        assert list_dispatches(frame) == [SNAPSHOT]
        assert frame.dispatches[0].inputs[0].execution_id == 3
        send_events(scheduler, at, ExecutionStarted(4), ExecutionFinished(4, 0))
        send_events(scheduler, at, TaskControl(upstream, ControlAction.FORCE_RERUN))
        frame = send_events(scheduler, at, ExecutionStarted(5), ExecutionFinished(5, 0))
        assert not frame.dispatches and scheduler.executions[4].inputs[0].execution_id == 3
        assert task.state == TaskState.SUCCESS
    else:
        assert not frame.dispatches and task.state == TaskState.OVERDUE


def test_late_binding_wakes_affected_nodes_only():
    """Wake only reports that depend on the newly supplied feed.

    :returns: None.
    :raises AssertionError: The observed schedule differs from the expected outcome.
    """
    scheduler = StepScheduler()
    child = TaskSpec(SNAPSHOT, TaskDependency(EXCHANGE))
    frame = send_events(
        scheduler, OPEN_TIME, LOCAL_WORKER, child, TaskSpec(ALERT, TaskDependency(VENDOR))
    )
    assert not frame.dispatches and "has not been registered" in frame.evaluations[SNAPSHOT].reason
    assert scheduler.get_next_time() is None
    scheduler.post_events(
        OPEN_TIME + MINUTE, TaskSpec(EXCHANGE, TaskDependency(SNAPSHOT)), TaskSpec(VENDOR)
    )
    assert scheduler.step_frame().rejected
    assert EXCHANGE not in scheduler.tasks and VENDOR not in scheduler.tasks
    frame = send_events(scheduler, OPEN_TIME + 2 * MINUTE, TaskSpec(EXCHANGE))
    assert set(frame.evaluations) == {EXCHANGE, SNAPSHOT}
    assert not send_events(scheduler, OPEN_TIME + 2 * MINUTE, child, TaskSpec(EXCHANGE)).evaluations
    frame = send_events(
        scheduler, OPEN_TIME + 3 * MINUTE, ExecutionStarted(1), ExecutionFinished(1, 0)
    )
    assert set(frame.evaluations) == {SNAPSHOT}
    assert list_dispatches(frame) == [SNAPSHOT]
