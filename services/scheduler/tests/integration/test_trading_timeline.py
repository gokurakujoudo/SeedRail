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
    exchange_id, vendor_id = (attempt.execution_id for attempt in frame.dispatches)
    assert frame.occupied == {"local": 2}
    assert scheduler.tasks[EXCHANGE].state == TaskState.READY
    send_events(
        scheduler,
        OPEN_TIME,
        ExecutionAccepted(exchange_id),
        ExecutionAccepted(exchange_id),
        ExecutionStarted(exchange_id),
        ExecutionStarted(vendor_id),
    )
    assert scheduler.tasks[EXCHANGE].state == TaskState.RUNNING
    frame = send_events(scheduler, OPEN_TIME + MINUTE, ExecutionFinished(exchange_id, 0))
    assert list_dispatches(frame) == [SNAPSHOT]
    assert frame.dispatches[0].inputs[0].execution_id == exchange_id
    assert scheduler.tasks[ALERT].decision.verdict == DependencyVerdict.WAITING
    frame = send_events(
        scheduler, OPEN_TIME + 3 * MINUTE, ExecutionFinished(vendor_id, vendor_exit_code)
    )
    assert list_dispatches(frame) == ([ALERT] if vendor_exit_code else [])
    if not vendor_exit_code:
        assert scheduler.tasks[ALERT].state == TaskState.WAIT_DEPENDENCY
        assert scheduler.tasks[ALERT].decision.verdict == DependencyVerdict.IMPOSSIBLE
    else:
        assert [e.execution_id for e in frame.dispatches[0].inputs] == [exchange_id, vendor_id]


def test_same_time_collects_inputs_before_decisions():
    """Prevent a false single-source alert when two feeds succeed together.

    :returns: None.
    :raises AssertionError: The observed schedule differs from the expected outcome.
    """
    traces = []
    for sequence in permutations([EXCHANGE, VENDOR]):
        scheduler = StepScheduler()
        send_events(scheduler, OPEN_TIME, LOCAL_WORKER, *build_feed_timeline())
        ids = {k: scheduler.tasks[k].active_id for k in sequence}
        send_events(
            scheduler, OPEN_TIME, ExecutionStarted(ids[EXCHANGE]), ExecutionStarted(ids[VENDOR])
        )
        for key in sequence:
            scheduler.post_events(OPEN_TIME + MINUTE, ExecutionFinished(ids[key], 0))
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
        TaskSpec(upstream, expected_exit_codes=[0], retries=1, retry_delay=5 * MINUTE),
    )
    first_id = scheduler.tasks[upstream].active_id
    snapshot_id = scheduler.tasks[SNAPSHOT].active_id
    send_events(scheduler, OPEN_TIME, ExecutionStarted(first_id), ExecutionFinished(first_id, 1))
    task = scheduler.tasks[SNAPSHOT]
    assert task.decision.verdict == DependencyVerdict.WAITING
    assert scheduler.get_next_time() == OPEN_TIME + 5 * MINUTE
    assert not scheduler.advance_clock(OPEN_TIME + 5 * MINUTE - timedelta.resolution)
    frame = scheduler.step_frame()
    assert frame.at == OPEN_TIME + 5 * MINUTE
    assert list_dispatches(frame) == [upstream]
    retry_id = frame.dispatches[0].execution_id
    assert retry_id != first_id
    send_events(scheduler, frame.at, ExecutionStarted(retry_id), ExecutionFinished(retry_id, 1))
    assert task.state == TaskState.WAIT_DEPENDENCY
    assert task.decision.verdict == DependencyVerdict.IMPOSSIBLE
    assert task.decision.evidence[0].key == upstream
    assert task.decision.evidence[0].execution_id == retry_id
    assert "load" in task.decision.reason and "Failure" in task.decision.reason
    frame = send_events(
        scheduler,
        OPEN_TIME + 6 * MINUTE,
        TaskSpec(VENDOR, not_before=OPEN_TIME + 90 * MINUTE),
        ExecutionFinished(first_id, 0),
    )
    assert SNAPSHOT not in frame.evaluations
    assert scheduler.executions[first_id].exit_code == 1
    at = OPEN_TIME + (20 if recover else 65) * MINUTE
    if not recover:
        scheduler.advance_clock(OPEN_TIME + 61 * MINUTE)
        assert task.state == TaskState.OVERDUE
    frame = send_events(scheduler, at, TaskControl(upstream, ControlAction.FORCE_RERUN))
    assert list_dispatches(frame) == [upstream]
    rerun_id = frame.dispatches[0].execution_id
    frame = send_events(
        scheduler,
        at,
        ExecutionStarted(rerun_id),
        ExecutionFinished(rerun_id, 0),
        ExecutionFinished(rerun_id, 0),
    )
    if recover:
        assert list_dispatches(frame) == [SNAPSHOT]
        assert frame.dispatches[0].inputs[0].execution_id == rerun_id
        send_events(scheduler, at, ExecutionStarted(snapshot_id), ExecutionFinished(snapshot_id, 0))
        send_events(scheduler, at, TaskControl(upstream, ControlAction.FORCE_RERUN))
        refresh_id = scheduler.tasks[upstream].active_id
        frame = send_events(
            scheduler, at, ExecutionStarted(refresh_id), ExecutionFinished(refresh_id, 0)
        )
        assert (
            not frame.dispatches
            and scheduler.executions[snapshot_id].inputs[0].execution_id == rerun_id
        )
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
    exchange_id = frame.dispatches[0].execution_id
    assert set(frame.evaluations) == {EXCHANGE, SNAPSHOT}
    assert not send_events(scheduler, OPEN_TIME + 2 * MINUTE, child, TaskSpec(EXCHANGE)).evaluations
    frame = send_events(
        scheduler,
        OPEN_TIME + 3 * MINUTE,
        ExecutionStarted(exchange_id),
        ExecutionFinished(exchange_id, 0),
    )
    assert set(frame.evaluations) == {SNAPSHOT}
    assert list_dispatches(frame) == [SNAPSHOT]
