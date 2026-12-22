"""Verify real-service outcomes independently of the networking layer."""

from datetime import UTC, date, datetime, timedelta

from seedrail_contracts.task_definitions import InstanceKey, TaskDependency, TaskSpec, TaskState
from seedrail_contracts.worker_dispatch import ExecutionReport
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    TaskControl,
    WorkerSnapshot,
    WorkerUpdate,
)
from seedrail_scheduler.runtime.scheduler_core import StepScheduler

START = datetime(2026, 2, 9, 9, tzinfo=UTC)
KEY = InstanceKey("quotes", date(2026, 2, 9))
HOST = WorkerSnapshot("A", 1, managed=True)


def send_frame(engine, *events, seconds=0):
    """Apply a single observed frame.

    :param engine: Pricing scheduler.
    :param events: Confirmed facts.
    :param seconds: Time since session open.
    :returns: Frame at the requested time.
    """
    at = START + timedelta(seconds=seconds)
    engine.post_events(at, *events)
    return engine.advance_clock(at)[-1]


def make_update(reason=None, eid=1, elapsed=2, code=None, started=True):
    """Prepare a complete or partial quote report.

    :param reason: Worker observation.
    :param eid: Target attempt.
    :param elapsed: Elapsed business seconds.
    :param code: Main process status.
    :param started: Whether launch occurred.
    :returns: A versioned Worker report.
    """
    report = ExecutionReport(
        revision=2 if reason else 1,
        source="market",
        execution_id=eid,
        ticket="local",
        accepted_at=START,
        started_at=START if started else None,
        finished_at=START + timedelta(seconds=elapsed) if reason else None,
        reason=reason,
        exit_code=code,
    )
    return WorkerUpdate(eid, "A", 1, report)


def test_live_timeout_and_cancel():
    """Hold reservations until a real stop or natural result arrives.

    :returns: None.
    """
    engine = StepScheduler()
    send_frame(engine, HOST, TaskSpec(KEY, timeout=timedelta(seconds=3)))
    send_frame(engine, make_update())
    frame = engine.step_frame()
    assert frame.reconcile == [1] and frame.occupied == {"A": 1}
    frame = send_frame(engine, TaskControl(KEY, ControlAction.CANCEL), seconds=5)
    assert frame.stop_requests == [1] and engine.tasks[KEY].state == TaskState.RUNNING
    frame = send_frame(engine, make_update("exit", code=2), seconds=10)
    assert frame.completed[0].outcome == TaskState.SUCCESS
    assert frame.occupied["A"] == 0 and frame.completed[0].finished_at == START + timedelta(
        seconds=2
    )


def test_observed_retry():
    """A delayed price failure has already served its retry delay.

    :returns: None.
    """
    engine = StepScheduler()
    send_frame(
        engine,
        HOST,
        TaskSpec(KEY, retries=1, retry_delay=timedelta(minutes=5), expected_exit_codes=[0]),
    )
    frame = send_frame(engine, make_update("exit", code=2), seconds=600)
    assert frame.completed[0].outcome == TaskState.FAILURE
    assert frame.dispatches[0].execution_id == 2
    assert engine.tasks[KEY].state == TaskState.READY


def test_preserve_evidence():
    """Keep the dispatched valuation eligible after upstream withdrawal.

    :returns: None.
    """
    engine = StepScheduler()
    fund = InstanceKey("valuation", KEY.as_of_date)
    send_frame(engine, HOST, TaskSpec(KEY), TaskSpec(fund, TaskDependency(KEY)))
    first = send_frame(engine, make_update("exit", code=0), seconds=2).dispatches[0]
    send_frame(engine, TaskControl(KEY, ControlAction.ABOLISH), seconds=3)
    cleared = send_frame(
        engine,
        WorkerSnapshot("A", 1, online=False, managed=True),
        WorkerUpdate(2, "A", 1, None),
        seconds=4,
    )
    assert not cleared.dispatches and engine.tasks[fund].state == TaskState.READY
    again = send_frame(engine, WorkerSnapshot("B", 1, managed=True), seconds=5).dispatches[0]
    assert again.worker == "B" and again.execution_id == 2 and again.dispatch_seq == 2
    assert first.inputs == again.inputs and first.inputs[0].state == TaskState.SUCCESS
    assert not send_frame(engine, make_update("exit", 2, code=1), seconds=7).completed


def test_early_reports():
    """Distinguish expiry, a canceled reservation and duplicate observations.

    :returns: None.
    """
    for reason, outcome in [("expired", TaskState.OVERDUE), ("cancel", TaskState.CANCELLED)]:
        engine = StepScheduler()
        send_frame(engine, HOST, TaskSpec(KEY))
        send_frame(engine, make_update(started=False))
        assert not send_frame(engine, make_update(started=False)).changes
        assert send_frame(engine, WorkerUpdate(1, "A", 1, None)).rejected
        send_frame(engine, make_update(reason, started=False), seconds=3)
        assert engine.tasks[KEY].state == outcome


def test_stop_during_withdrawal():
    """Revoking an unaccepted binding must honor a pending cancel or replacement.

    :returns: None.
    """
    for control, outcome in [
        (TaskControl(KEY, ControlAction.CANCEL), TaskState.CANCELLED),
        (TaskSpec(KEY, argv=("new",)), TaskState.ERROR),
    ]:
        engine = StepScheduler()
        send_frame(engine, HOST, TaskSpec(KEY))
        send_frame(engine, control)
        send_frame(engine, WorkerUpdate(1, "A", 1, None))
        assert engine.executions[1].outcome == outcome
