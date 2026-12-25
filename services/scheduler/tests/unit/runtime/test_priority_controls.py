"""Check priority changes during real valuation and market-feed decisions."""

from dataclasses import replace

import pytest
from scenarios.pricing_scenario import ALERT, EXCHANGE, MINUTE, OPEN_TIME, SNAPSHOT, send_events
from seedrail_contracts.management_messages import DeskControl, TemporaryTask
from seedrail_contracts.task_definitions import TaskDependency, TaskSpec, TaskState
from seedrail_contracts.worker_dispatch import ExecutionReport
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
    WorkerSnapshot,
    WorkerUpdate,
)
from seedrail_scheduler.runtime.scheduler_core import StepScheduler


def test_compare_price_registration():
    """Retain an expedited price run on ordinary reseed until the template changes.

    :returns: None.
    :raises AssertionError: The scheduler confuses an operator override with a template update.
    """
    desk = StepScheduler()
    feed = TaskSpec(EXCHANGE, not_before=OPEN_TIME + MINUTE)
    send_events(desk, OPEN_TIME, feed)
    assert desk.tasks[EXCHANGE].get_registered_spec() == feed
    release = TaskControl(EXCHANGE, ControlAction.MARK_AS_READY, 0, priority=8000)
    send_events(desk, OPEN_TIME, release)
    active = desk.tasks[EXCHANGE]
    assert active.spec.priority == 8000 and active.get_registered_spec().priority == 3000
    send_events(desk, OPEN_TIME, feed)
    assert desk.tasks[EXCHANGE] is active and active.active_id == 2
    send_events(desk, OPEN_TIME, replace(feed, priority=8000))
    assert desk.tasks[EXCHANGE].task_instance_version == 2


def test_limit_market_priorities():
    """Keep formal zero and the narrower operator range distinct.

    :returns: None.
    :raises AssertionError: A malformed, coerced or out-of-range priority was accepted.
    """
    draft = dict(as_of_date=EXCHANGE.as_of_date, argv=["report"])
    assert TaskSpec(EXCHANGE).priority == 3000
    assert TemporaryTask(**draft).priority == 2000
    for value in (-1, 10000, True, 1.5, "50"):
        with pytest.raises(ValueError):
            TaskSpec(EXCHANGE, priority=value)
        with pytest.raises(ValueError):
            DeskControl(key=EXCHANGE, expected_version=0, action="force_rerun", priority=value)
    for value in (999, 8001, True, "1500", 1000.0):
        with pytest.raises(ValueError):
            TemporaryTask(**draft, priority=value)
    for value in (1000, 8000):
        assert TemporaryTask(**draft, priority=value).freeze_task("price").priority == value
    with pytest.raises(ValueError, match="pause"):
        TaskControl(EXCHANGE, ControlAction.PAUSE, priority=7000)
    for value in (0, 9999):
        assert TaskSpec(EXCHANGE, priority=value).priority == value


@pytest.mark.parametrize("held", [True, False])
def test_expedite_blocked_publication(held):
    """Publish before approval and check the old waiting result across versions.

    :param held: Whether the publication was paused before it was expedited.
    :returns: None.
    :raises AssertionError: A superseded wait retries or changes the wrong aggregate.
    """
    desk = StepScheduler()
    task = TaskSpec(
        SNAPSHOT,
        TaskDependency(EXCHANGE),
        expected_exit_codes=[0],
        initial_state=TaskState.PAUSED if held else TaskState.INITIALIZED,
    )
    send_events(desk, OPEN_TIME, WorkerSnapshot("quotes", 1), task)
    mark = TaskControl(SNAPSHOT, ControlAction.MARK_AS_READY, 0, priority=0)
    frame = send_events(desk, OPEN_TIME, mark)
    assert frame.completed[0].outcome == ("Error" if held else "Abolished")
    assert frame.dispatches[0].execution_id == 2
    send_events(desk, OPEN_TIME, ExecutionStarted(2), ExecutionFinished(2, 1))
    assert desk.tasks[SNAPSHOT].state == ("Failure" if held else "Abolished")
    assert desk.executions[2].outcome == "Failure"


def test_release_final_retry():
    """Reprice a last delayed retry and open one full allowance at the new priority.

    :returns: None.
    :raises AssertionError: The failed attempt steals a retry from the new version.
    """
    desk = StepScheduler()
    task = TaskSpec(EXCHANGE, retries=1, retry_delay=MINUTE, expected_exit_codes=[0])
    send_events(desk, OPEN_TIME, WorkerSnapshot("prices", 1), task)
    mark = TaskControl(EXCHANGE, ControlAction.MARK_AS_READY, 0, priority=9000)
    frame = send_events(desk, OPEN_TIME, ExecutionStarted(1), ExecutionFinished(1, 1), mark)
    assert frame.dispatches[0].execution_id == 3
    send_events(desk, OPEN_TIME, ExecutionStarted(3), ExecutionFinished(3, 1))
    assert desk.step_frame().dispatches[0].execution_id == 4
    send_events(desk, OPEN_TIME + MINUTE, ExecutionStarted(4), ExecutionFinished(4, 1))
    force = TaskControl(EXCHANGE, ControlAction.FORCE_RERUN, 1)
    send_events(desk, desk.now, force)
    assert desk.tasks[EXCHANGE].spec.priority == 9000
    send_events(desk, desk.now, ExecutionStarted(5), ExecutionFinished(5, 1))
    assert desk.get_next_time() is None and desk.tasks[EXCHANGE].attempts == [3, 4, 5]


def test_reassign_forced_settlement():
    """Retain the expedited settlement ID across a refusal and then settle a lost process.

    :returns: None.
    :raises AssertionError: Reassignment consumes a retry or a confirmed loss starts a new command.
    """
    desk = StepScheduler()
    task = TaskSpec(EXCHANGE, priority=0, retries=2, initial_state=TaskState.PAUSED)
    send_events(desk, OPEN_TIME, task, WorkerSnapshot("primary", 1, managed=True))
    mark = TaskControl(EXCHANGE, ControlAction.MARK_AS_READY, 0, priority=0)
    first = send_events(desk, OPEN_TIME, mark)
    assert first.dispatches[0].execution_id == 1
    send_events(desk, OPEN_TIME, ExecutionStarted(1), ExecutionFinished(1, 0))
    force = TaskControl(EXCHANGE, ControlAction.FORCE_RERUN, 0, priority=9999)
    sent = send_events(desk, OPEN_TIME, force)
    assert sent.dispatches[0].execution_id == 2
    rejected = WorkerUpdate(2, "primary", 1, None)
    redirected = send_events(
        desk,
        OPEN_TIME,
        WorkerSnapshot("primary", 1, online=False, managed=True),
        WorkerSnapshot("spare", 1, managed=True),
        rejected,
    )
    assert redirected.dispatches[0].execution_id == 2
    assert redirected.dispatches[0].dispatch_seq == 2
    assert redirected.occupied == {"primary": 0, "spare": 1}
    end = OPEN_TIME + MINUTE
    lost = WorkerUpdate(
        2,
        "spare",
        2,
        ExecutionReport(
            source="pricing",
            ticket="recovered",
            revision=2,
            execution_id=2,
            accepted_at=OPEN_TIME,
            started_at=OPEN_TIME,
            finished_at=end,
            reason="lost",
        ),
    )
    closed = send_events(desk, end, rejected, lost, lost)
    assert len(closed.completed) == 1 and closed.completed[0].state == "Error"
    assert not closed.dispatches and closed.next_at is None and not any(closed.occupied.values())
    assert desk.tasks[EXCHANGE].state == TaskState.SUCCESS
    assert desk.tasks[EXCHANGE].spec.priority == 9999 and len(desk.executions) == 2


@pytest.mark.parametrize("withdraw_first", [False, True])
def test_replace_unaccepted_quotes(withdraw_first):
    """Send the price failure alert even when a Worker withdrew before replacement.

    :param withdraw_first: Whether the first host proved nonacceptance before the new Seed.
    :returns: None.
    :raises AssertionError: Withdrawal timing masks the corrected feed's business failure.
    """
    desk = StepScheduler()
    host = WorkerSnapshot("market", 1, managed=True)
    original = TaskSpec(EXCHANGE, expected_exit_codes=[0], retries=2)
    alert = TaskSpec(ALERT, TaskDependency(EXCHANGE, TaskState.FAILURE))
    first = send_events(desk, OPEN_TIME, original, alert, host).dispatches[0]
    withdrawal = WorkerUpdate(first.execution_id, "market", 1, None)
    if withdraw_first:
        send_events(desk, OPEN_TIME, replace(host, online=False), withdrawal)
    replacement = replace(original, priority=9500, retries=0)
    frame = send_events(desk, OPEN_TIME, replacement)
    if not withdraw_first:
        assert frame.stop_requests == [first.execution_id]
        frame = send_events(desk, OPEN_TIME, replace(host, online=False), withdrawal)
    assert not frame.stop_requests and not frame.dispatches
    assert frame.occupied == {"market": 0}
    assert frame.completed[0].outcome == TaskState.ERROR
    assert "superseded by a new task instance version" in (frame.completed[0].error or "")
    next_host = WorkerSnapshot("spare", 1, managed=True)
    correction = send_events(desk, OPEN_TIME, next_host).dispatches[0]
    assert correction.task_instance_version == 1 and correction.attempt == 1
    eid = correction.execution_id
    failed = send_events(desk, OPEN_TIME, ExecutionStarted(eid), ExecutionFinished(eid, 9))
    assert desk.tasks[EXCHANGE].state == TaskState.FAILURE
    assert [e.key for e in failed.dispatches] == [ALERT]
    assert failed.dispatches[0].inputs[0].execution_id == eid
