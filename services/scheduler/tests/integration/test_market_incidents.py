"""Replay market outages on an isolated SQLite clock without wall-time delays."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from seedrail_contracts.control_actions import ControlAction
from seedrail_contracts.task_definitions import InstanceKey, TaskSpec, TaskState
from seedrail_contracts.worker_dispatch import ExecutionReport
from seedrail_scheduler.domain.execution_records import TaskControl, WorkerSnapshot, WorkerUpdate
from seedrail_scheduler.store.service_runtime import ServiceRuntime

START = datetime(2026, 11, 27, 7, 20, tzinfo=UTC)
CUSTODY = InstanceKey('fund_nav("UK").custody_positions', START.date())
SHADOW = InstanceKey('fund_nav("UK").shadow_positions', START.date())
MARKET = WorkerSnapshot("market", 2, managed=True)


def record_update(engine, eid, reason=None, seconds=0):
    """Model an observed process tree, including a delayed terminal report.

    :param engine: Test-owned runtime with an existing dispatch.
    :param eid: Assigned execution ID.
    :param reason: Optional Worker result.
    :param seconds: Actual stop time relative to dispatch.
    :returns: Cumulative report for this particular execution.
    """
    at = engine.executions[eid].dispatched_at
    fact = ExecutionReport(
        source=engine.source,
        ticket=f"custody-{eid}",
        revision=2 if reason else 1,
        execution_id=eid,
        accepted_at=at,
        started_at=at + timedelta(seconds=1),
        finished_at=at + timedelta(seconds=seconds) if reason else None,
        reason=reason,
        exit_code=0 if reason == "exit" else None,
    )
    return WorkerUpdate(eid, MARKET.name, 1, fact)


def test_restore_missed_retry(tmp_path):
    """A timed-out command can miss its retry window and still be rerun manually.

    :param tmp_path: Private SQLite journal.
    :returns: None.
    """
    path = tmp_path / "custody.sqlite"
    cutoff = START + timedelta(minutes=3)
    expiry = cutoff + timedelta.resolution
    with ServiceRuntime(path) as engine:
        spec = TaskSpec(
            CUSTODY,
            deadline=cutoff,
            timeout=timedelta(seconds=30),
            retries=1,
            retry_delay=timedelta(minutes=5),
        )
        engine.post_events(START, MARKET, spec)
        engine.step_frame()
        engine.post_events(START + timedelta(seconds=1), record_update(engine, 1))
        engine.step_frame()
        reconcile = engine.step_frame()
        assert reconcile.reconcile == [1] and reconcile.occupied["market"] == 1
        assert engine.tasks[CUSTODY].state == TaskState.RUNNING
        timeout = record_update(engine, 1, "timeout", 32)
        engine.post_events(START + timedelta(seconds=32), timeout)
        failed = engine.step_frame()
        assert failed.occupied["market"] == 0 and failed.completed[0].state == TaskState.ERROR
        assert engine.tasks[CUSTODY].state == TaskState.WAIT_TIME
        assert engine.tasks[CUSTODY].retry_at == START + timedelta(seconds=332)
        engine.advance_clock(cutoff)
        assert engine.executions[2].state == TaskState.WAIT_TIME
        engine.advance_clock(expiry)
        assert engine.tasks[CUSTODY].state == TaskState.OVERDUE
        assert engine.executions[2].dispatched_at is None
        assert engine.state_changed_at[CUSTODY, 0] == expiry
    with ServiceRuntime(path) as engine:
        assert engine.state_changed_at[CUSTODY, 0] == expiry
        manual = START + timedelta(minutes=4)
        engine.post_events(manual, MARKET, TaskControl(CUSTODY, ControlAction.FORCE_RERUN, 0))
        assert engine.step_frame().dispatches[0].execution_id == 3
        engine.post_events(
            manual + timedelta(seconds=10), timeout, record_update(engine, 3, "exit", 10)
        )
        engine.advance_clock(START + timedelta(minutes=10))
        assert [e.state for e in engine.executions.values()] == [
            TaskState.ERROR,
            TaskState.OVERDUE,
            TaskState.SUCCESS,
        ]
        assert engine.tasks[CUSTODY].state == TaskState.SUCCESS
        assert engine.executions[3].manual_action == ControlAction.FORCE_RERUN
        assert not engine.list_bindings("market")


def test_reconnect_after_retry_delay(tmp_path):
    """Keep custody reserved offline and admit the queued shadow check on reconnection.

    :param tmp_path: Test-owned runtime folder.
    :returns: None.
    """
    with ServiceRuntime(tmp_path / "loss.sqlite") as engine:
        engine.post_events(
            START,
            MARKET,
            TaskSpec(CUSTODY, retries=1, retry_delay=timedelta(minutes=5)),
            TaskSpec(SHADOW, not_before=START + timedelta(minutes=5)),
        )
        engine.step_frame()
        engine.post_events(START + timedelta(seconds=1), record_update(engine, 1))
        engine.post_events(START + timedelta(seconds=5), replace(MARKET, online=False))
        engine.advance_clock(START + timedelta(minutes=6))
        assert engine.tasks[SHADOW].state == TaskState.READY
        assert engine.tasks[CUSTODY].state == TaskState.RUNNING
        assert [e.execution_id for e in engine.list_bindings("market")] == [1]
        reconnect = START + timedelta(minutes=7)
        lost = record_update(engine, 1, "lost", 20)
        engine.post_events(reconnect, MARKET, lost)
        resumed = engine.step_frame()
        assert resumed.completed[0].state == TaskState.ERROR
        assert engine.executions[1].finished_at == START + timedelta(seconds=20)
        assert {e.execution_id for e in resumed.dispatches} == {2, 3}
        assert engine.executions[3].dispatched_at == reconnect
        assert engine.tasks[CUSTODY].attempts == [1, 3]
        engine.post_events(
            reconnect + timedelta(seconds=10),
            lost,
            record_update(engine, 2, "exit", 10),
            record_update(engine, 3, "exit", 10),
        )
        assert engine.step_frame().occupied["market"] == 0
        assert engine.tasks[CUSTODY].state == engine.tasks[SHADOW].state == TaskState.SUCCESS
        assert len(engine.executions) == 3
