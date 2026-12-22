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
from seedrail_contracts.task_definitions import (
    InstanceKey,
    TaskDependency,
    TaskSpec,
    TaskState,
)
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
    WorkerSnapshot,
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
    publication = InstanceKey("pricing.release_fund_prices", MONDAY)
    release = TaskSpec(publication, TaskDependency(SNAPSHOT, TaskState.SUCCESS))
    pricing = WorkerSnapshot("pricing", 1, {"pricing"})
    mark = TaskControl(SNAPSHOT, ControlAction.MARK_AS_READY)
    force = TaskControl(SNAPSHOT, ControlAction.FORCE_RERUN)
    stop = TaskControl(SNAPSHOT, ControlAction.CANCEL)
    send_events(scheduler, OPEN_TIME, source, release, pricing)
    initial_id = scheduler.tasks[SNAPSHOT].active_id
    publication_id = scheduler.tasks[publication].active_id
    assert scheduler.executions[initial_id].state == TaskState.WAIT_TIME
    first = send_events(scheduler, OPEN_TIME, mark)
    assert first.dispatches[0].execution_id == initial_id
    assert list_dispatches(first) == [SNAPSHOT] and first.dispatches[0].inputs == ()
    send_events(scheduler, OPEN_TIME, ExecutionStarted(initial_id))
    late = OPEN_TIME + 5 * MINUTE
    scheduler.post_events(late, force)
    blocked = scheduler.step_frame()
    assert f"Stop execution {initial_id}" in blocked.rejected[0]
    assert scheduler.tasks[SNAPSHOT].attempts == [initial_id]
    cancelled = send_events(scheduler, late, stop, WorkerSnapshot("pricing", 1, online=False))
    assert cancelled.completed[0].outcome == TaskState.CANCELLED
    queued = send_events(scheduler, late, force)
    assert not queued.dispatches and not queued.reconcile
    task = scheduler.tasks[SNAPSHOT]
    rerun_id = task.active_id
    assert task.state == TaskState.READY and rerun_id not in (initial_id, publication_id)
    assert scheduler.tasks[publication].state == TaskState.WAIT_DEPENDENCY
    assert EXCHANGE not in scheduler.tasks
    assigned = send_events(scheduler, late + MINUTE, pricing, ExecutionFinished(initial_id, 0))
    assert list_dispatches(assigned) == [SNAPSHOT]
    assert assigned.dispatches[0].execution_id == rerun_id
    assert assigned.dispatches[0].inputs == ()
    started = send_events(scheduler, late + MINUTE, ExecutionStarted(rerun_id))
    assert not started.warnings and not started.reconcile
    output = send_events(scheduler, late + MINUTE, ExecutionFinished(rerun_id, 0))
    assert list_dispatches(output) == [publication]
    assert output.dispatches[0].inputs[0].execution_id == rerun_id
    send_events(
        scheduler,
        late + MINUTE,
        ExecutionStarted(publication_id),
        ExecutionFinished(publication_id, 0),
    )
    assert task.attempts == [initial_id, rerun_id] and task.result_id == rerun_id
    assert scheduler.executions[initial_id].outcome == TaskState.CANCELLED
    assert scheduler.tasks[publication].state == TaskState.SUCCESS
    assert scheduler.get_next_time() is None


def test_publish_snapshot_from_expedited_retry():
    """Publish only after the third price import succeeds on a reconnected worker.

    :returns: None.
    :raises AssertionError: Early release changes the retry identity or publication evidence.
    """
    scheduler = StepScheduler()
    worker = WorkerSnapshot("quotes", 1)
    feed = TaskSpec(EXCHANGE, expected_exit_codes=[0], retries=2, retry_delay=5 * MINUTE)
    report = TaskSpec(SNAPSHOT, TaskDependency(EXCHANGE))
    mark = TaskControl(EXCHANGE, ControlAction.MARK_AS_READY)
    opening = send_events(scheduler, OPEN_TIME, worker, feed, report)
    first = opening.dispatches[0].execution_id
    task = scheduler.tasks[EXCHANGE]
    send_events(scheduler, OPEN_TIME, ExecutionStarted(first), ExecutionFinished(first, 1))
    second = task.active_id
    early = send_events(scheduler, OPEN_TIME + MINUTE, mark)
    assert early.dispatches[0].execution_id == second
    send_events(scheduler, early.at, ExecutionStarted(second), ExecutionFinished(second, 2))
    third = task.active_id
    assert task.state == TaskState.WAIT_TIME and task.retries_used == 2
    assert scheduler.executions[third].manual_action is None
    queued = send_events(
        scheduler, early.at + MINUTE, WorkerSnapshot("quotes", 1, online=False), mark
    )
    assert not queued.dispatches and task.state == TaskState.READY
    assert scheduler.tasks[SNAPSHOT].state == TaskState.WAIT_DEPENDENCY
    assert not scheduler.advance_clock(OPEN_TIME + 7 * MINUTE)
    resumed = send_events(scheduler, scheduler.now, worker)
    assert list_dispatches(resumed) == [EXCHANGE]
    assert resumed.dispatches[0].execution_id == third
    release = send_events(
        scheduler, scheduler.now, ExecutionStarted(third), ExecutionFinished(third, 0)
    )
    assert task.attempts == [first, second, third] and task.result_id == third
    assert list_dispatches(release) == [SNAPSHOT]
    snapshot = release.dispatches[0]
    assert snapshot.inputs[0].execution_id == third
    send_events(
        scheduler,
        scheduler.now,
        ExecutionStarted(snapshot.execution_id),
        ExecutionFinished(snapshot.execution_id, 0),
    )
    assert scheduler.tasks[SNAPSHOT].state == TaskState.SUCCESS
    assert scheduler.get_next_time() is None


def test_hold_publication_through_feed_arrival():
    """Keep a price publication on hold when the exchange feed arrives.

    :returns: None.
    :raises AssertionError: An upstream event bypasses a hold or a resume loses its evidence.
    """
    scheduler = StepScheduler()
    worker = WorkerSnapshot("quotes", 1)
    task = TaskSpec(SNAPSHOT, TaskDependency(EXCHANGE))
    send_events(scheduler, OPEN_TIME, worker, task)
    report = scheduler.tasks[SNAPSHOT]
    original = report.active_id
    assert report.state == TaskState.WAIT_DEPENDENCY
    hold = TaskControl(SNAPSHOT, ControlAction.PAUSE)
    resume = TaskControl(SNAPSHOT, ControlAction.RESUME)
    frame = send_events(scheduler, OPEN_TIME, hold, TaskSpec(EXCHANGE))
    (feed,) = frame.dispatches
    arrival = send_events(
        scheduler,
        OPEN_TIME + MINUTE,
        ExecutionStarted(feed.execution_id),
        ExecutionFinished(feed.execution_id, 0),
    )
    assert not arrival.dispatches and report.state == TaskState.PAUSED
    assert report.decision is None and scheduler.get_next_time() is None
    released = send_events(scheduler, OPEN_TIME + 2 * MINUTE, resume)
    assert [e.after for e in released.changes] == [TaskState.WAIT_TIME, TaskState.READY]
    (snapshot,) = released.dispatches
    assert (
        snapshot.execution_id == original and snapshot.inputs[0].execution_id == feed.execution_id
    )
    send_events(scheduler, released.at, ExecutionStarted(original), ExecutionFinished(original, 0))
    assert report.state == TaskState.SUCCESS


def test_replace_paused_price_retry():
    """Close a paused retry as an error when a new price task supersedes it.

    :returns: None.
    :raises AssertionError: A superseded retry restarts or exposes the wrong upstream result.
    """
    scheduler = StepScheduler()
    quote = TaskSpec(EXCHANGE, expected_exit_codes=[0], retries=3, retry_delay=5 * MINUTE)
    report = TaskSpec(SNAPSHOT, TaskDependency(EXCHANGE))
    first = send_events(scheduler, OPEN_TIME, WorkerSnapshot("quotes", 1), quote, report)
    eid = first.dispatches[0].execution_id
    send_events(
        scheduler,
        OPEN_TIME,
        ExecutionStarted(eid),
        ExecutionFinished(eid, 9),
        TaskControl(EXCHANGE, ControlAction.PAUSE),
    )
    feed = scheduler.tasks[EXCHANGE]
    assert feed.state == TaskState.PAUSED and scheduler.get_next_time() is None
    retry = feed.active_id
    replaced = send_events(
        scheduler,
        OPEN_TIME + MINUTE,
        TaskSpec(EXCHANGE, priority=2, initial_state=TaskState.PAUSED),
    )
    (closed,) = replaced.completed
    assert closed.execution_id == retry and closed.outcome == TaskState.ERROR
    assert "new task instance version" in closed.error
    assert feed.state == TaskState.FAILURE and feed.result_id == eid
    assert feed.attempts == [eid, retry] and feed.active_id is None
    assert not replaced.dispatches and scheduler.tasks[SNAPSHOT].state == TaskState.WAIT_DEPENDENCY
    assert scheduler.get_next_time() is None


def test_renew_retries_for_each_price_correction():
    """Give each manual import two retries after the previous import exhausted both.

    :returns: None.
    :raises AssertionError: A retry disappears, starts early or publishes unconfirmed prices.
    """
    scheduler = StepScheduler()
    feed = TaskSpec(EXCHANGE, expected_exit_codes=[0], retries=2, retry_delay=MINUTE)
    report = TaskSpec(SNAPSHOT, TaskDependency(EXCHANGE))
    frame = send_events(scheduler, OPEN_TIME, WorkerSnapshot("quotes", 1), feed, report)
    task = scheduler.tasks[EXCHANGE]
    force = TaskControl(EXCHANGE, ControlAction.FORCE_RERUN)
    for batch in range(3):
        if batch:
            assert task.state == TaskState.FAILURE and task.retries_used == 2
            assert scheduler.get_next_time() is None
            frame = send_events(scheduler, frame.at + MINUTE, force)
        for used in range(3):
            (attempt,) = frame.dispatches
            assert attempt.key == EXCHANGE and task.retries_used == used
            assert attempt.attempt == batch * 3 + used + 1
            manual = batch > 0 and used == 0
            assert attempt.manual_action == (ControlAction.FORCE_RERUN if manual else None)
            assert scheduler.tasks[SNAPSHOT].state == TaskState.WAIT_DEPENDENCY
            eid = attempt.execution_id
            code = 0 if batch == 2 and used == 2 else 2
            frame = send_events(
                scheduler, frame.at, ExecutionStarted(eid), ExecutionFinished(eid, code)
            )
            if used < 2:
                assert task.state == TaskState.WAIT_TIME and frame.next_at == frame.at + MINUTE
                frame = scheduler.step_frame()
    assert task.state == TaskState.SUCCESS and len(task.attempts) == 9
    (snapshot,) = frame.dispatches
    assert snapshot.key == SNAPSHOT and snapshot.inputs[0].execution_id == task.attempts[-1]
    send_events(
        scheduler,
        frame.at,
        ExecutionStarted(snapshot.execution_id),
        ExecutionFinished(snapshot.execution_id, 0),
    )
    assert scheduler.tasks[SNAPSHOT].state == TaskState.SUCCESS
    assert scheduler.get_next_time() is None
