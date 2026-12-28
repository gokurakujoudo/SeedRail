"""Check how pricing jobs compete for slots and recover from worker errors."""

from datetime import timedelta

from scenarios.pricing_scenario import (
    ALERT,
    EXCHANGE,
    LOCAL_WORKER,
    MINUTE,
    OPEN_TIME,
    SNAPSHOT,
    VENDOR,
    list_dispatches,
    send_events,
)
from seedrail_contracts.task_definitions import (
    TaskDependency,
    TaskSpec,
    TaskState,
)
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    DependencyVerdict,
    ExecutionAccepted,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
    WorkerSnapshot,
)
from seedrail_scheduler.runtime.scheduler_core import StepScheduler


def test_capacity_and_deadline_equal_in_same_frame():
    """Reserve a released slot for the priority snapshot at its exact cutoff.

    :returns: None.
    :raises AssertionError: The observed schedule differs from the expected outcome.
    """
    scheduler = StepScheduler()
    due = OPEN_TIME + MINUTE
    report = TaskSpec(
        SNAPSHOT, TaskDependency(EXCHANGE), not_before=due, deadline=due, priority=9000
    )
    send_events(
        scheduler,
        OPEN_TIME,
        WorkerSnapshot("cpu", 1),
        report,
        TaskSpec(EXCHANGE),
        TaskSpec(VENDOR, not_before=due),
    )
    exchange_id = scheduler.tasks[EXCHANGE].active_id
    snapshot_id = scheduler.tasks[SNAPSHOT].active_id
    send_events(scheduler, OPEN_TIME, ExecutionStarted(exchange_id))
    assert scheduler.tasks[SNAPSHOT].state == TaskState.WAIT_TIME
    frame = send_events(scheduler, due, ExecutionFinished(exchange_id, 0))
    assert list_dispatches(frame) == [SNAPSHOT]
    assert scheduler.executions[scheduler.tasks[VENDOR].active_id].dispatched_at is None
    # The process started on time even though its report arrived late.
    send_events(scheduler, due + MINUTE, ExecutionStarted(snapshot_id, actual_start=due))
    assert scheduler.tasks[SNAPSHOT].state == TaskState.RUNNING
    assert list_dispatches(
        send_events(scheduler, due + 2 * MINUTE, ExecutionFinished(snapshot_id, 0))
    ) == [VENDOR]


def test_unavailable_then_overdue_does_not_restart():
    """Keep an expired load closed when a worker comes online late.

    :returns: None.
    :raises AssertionError: The observed schedule differs from the expected outcome.
    """
    scheduler = StepScheduler()
    send_events(scheduler, OPEN_TIME, TaskSpec(EXCHANGE, deadline=OPEN_TIME + MINUTE))
    assert scheduler.tasks[EXCHANGE].state == TaskState.READY
    assert not scheduler.advance_clock(OPEN_TIME + MINUTE)
    frame = scheduler.step_frame()
    assert frame.at == OPEN_TIME + MINUTE + timedelta.resolution
    assert scheduler.tasks[EXCHANGE].state == TaskState.OVERDUE
    assert not send_events(scheduler, frame.at, LOCAL_WORKER).dispatches


def test_worker_match_capacity_disconnect_and_reconnect():
    """Preserve reservations through disconnects and release them on cancellation.

    :returns: None.
    :raises AssertionError: The observed schedule differs from the expected outcome.
    """
    scheduler = StepScheduler()
    tagged = WorkerSnapshot("a", 1, {"report", "cn"})
    frame = send_events(
        scheduler,
        OPEN_TIME,
        WorkerSnapshot("b", 1),
        tagged,
        TaskSpec(EXCHANGE, tags={"report"}),
        TaskSpec(VENDOR, priority=4000, tags={"cn"}),
        TaskSpec(SNAPSHOT, tags={"us"}),
    )
    assert list_dispatches(frame) == [VENDOR]
    vendor_id = frame.dispatches[0].execution_id
    assert frame.dispatches[0].worker == "a"
    send_events(scheduler, OPEN_TIME, ExecutionAccepted(vendor_id), ExecutionAccepted(vendor_id))
    assert scheduler.tasks[VENDOR].state == TaskState.READY
    frame = send_events(scheduler, OPEN_TIME, WorkerSnapshot("a", 1, online=False))
    assert frame.occupied["a"] == 1 and not frame.dispatches
    frame = send_events(
        scheduler, OPEN_TIME, tagged, ExecutionStarted(vendor_id), ExecutionStarted(vendor_id)
    )
    assert frame.occupied["a"] == 1 and not frame.dispatches
    frame = send_events(scheduler, OPEN_TIME, TaskControl(VENDOR, ControlAction.CANCEL))
    assert scheduler.tasks[VENDOR].state == TaskState.CANCELLED
    assert list_dispatches(frame) == [EXCHANGE]
    assert (
        scheduler.tasks[SNAPSHOT].state == TaskState.READY
        and scheduler.executions[scheduler.tasks[SNAPSHOT].active_id].worker is None
    )
    assert not send_events(scheduler, OPEN_TIME, ExecutionFinished(vendor_id, 0)).dispatches


def test_timeout_error_and_zero_delay_retry():
    """Retry a timed-out import immediately and trigger the error handler.

    :returns: None.
    :raises AssertionError: The observed schedule differs from the expected outcome.
    """
    scheduler = StepScheduler()
    send_events(
        scheduler,
        OPEN_TIME,
        LOCAL_WORKER,
        TaskSpec(EXCHANGE, timeout=MINUTE, retries=1),
        TaskSpec(SNAPSHOT, TaskDependency(EXCHANGE, TaskState.ERROR)),
    )
    send_events(scheduler, OPEN_TIME, ExecutionStarted(1))
    frame = scheduler.step_frame()
    assert frame.at == OPEN_TIME + MINUTE and list_dispatches(frame) == [EXCHANGE]
    assert "Execution 1 timed out" in scheduler.executions[1].error
    retry_id = frame.dispatches[0].execution_id
    frame = send_events(scheduler, frame.at, ExecutionFinished(retry_id, error="spawn failed"))
    assert scheduler.tasks[EXCHANGE].state == TaskState.ERROR
    assert list_dispatches(frame) == [SNAPSHOT]
    assert scheduler.executions[retry_id].started_at is None


def test_skip_abolish_and_invalid_commands():
    """Restore an abolished price feed while protecting an active snapshot.

    :returns: None.
    :raises AssertionError: The observed schedule differs from the expected outcome.
    """
    scheduler = StepScheduler()
    send_events(
        scheduler,
        OPEN_TIME,
        TaskSpec(EXCHANGE),
        TaskSpec(VENDOR),
        TaskSpec(SNAPSHOT, TaskDependency(EXCHANGE)),
        TaskSpec(ALERT, TaskDependency(VENDOR)),
    )
    opening = send_events(
        scheduler,
        OPEN_TIME,
        LOCAL_WORKER,
        TaskControl(EXCHANGE, ControlAction.SKIP),
    )
    assert set(list_dispatches(opening)) == {SNAPSHOT, VENDOR}
    vendor = scheduler.tasks[VENDOR].active_id
    frame = send_events(
        scheduler,
        OPEN_TIME,
        TaskControl(VENDOR, ControlAction.ABOLISH),
        ExecutionStarted(vendor),
        ExecutionFinished(vendor, 2),
    )
    assert not frame.dispatches
    assert scheduler.tasks[VENDOR].state == TaskState.ABOLISHED
    entry = scheduler.executions[vendor]
    assert entry.state == TaskState.ABOLISHED and entry.outcome == TaskState.SUCCESS
    assert entry.exit_code == 2 and entry.corrections[0].previous == TaskState.SUCCESS
    assert scheduler.tasks[ALERT].decision.verdict == DependencyVerdict.IMPOSSIBLE
    assert scheduler.get_next_time() is None
    scheduler.post_events(
        OPEN_TIME,
        TaskControl(VENDOR, ControlAction.FORCE_RERUN),
        TaskControl(SNAPSHOT, ControlAction.SKIP),
        ExecutionFinished(999, 0),
    )
    rerun = scheduler.step_frame()
    assert len(rerun.rejected) == 2
    assert scheduler.tasks[SNAPSHOT].active_id == next(
        e.execution_id for e in opening.dispatches if e.key == SNAPSHOT
    )
    assert list_dispatches(rerun) == [VENDOR]
    assert scheduler.tasks[ALERT].decision.verdict == DependencyVerdict.WAITING
    attempt = rerun.dispatches[0]
    assert attempt.attempt == 2 and attempt.manual_action == ControlAction.FORCE_RERUN
    released = send_events(
        scheduler,
        OPEN_TIME,
        ExecutionStarted(attempt.execution_id),
        ExecutionFinished(attempt.execution_id, 0),
    )
    assert list_dispatches(released) == [ALERT]
    assert released.dispatches[0].inputs[0].execution_id == attempt.execution_id
