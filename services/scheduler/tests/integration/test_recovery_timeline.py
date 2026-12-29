"""Cross a maintenance boundary, a delayed failure and a multi-task version change."""

import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from rpc_examples import make_seed
from seedrail_contracts.task_definitions import InstanceKey, TaskSpec
from seedrail_contracts.worker_dispatch import ExecutionReport
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionStarted,
    ExecutionSuperseded,
    TaskControl,
    WorkerSnapshot,
    WorkerUpdate,
)
from seedrail_scheduler.domain.worker_events import MaintenanceControl
from seedrail_scheduler.store.service_runtime import ServiceRuntime

OPEN = datetime(2026, 2, 6, 8, 59, tzinfo=UTC)
MINUTE = timedelta(minutes=1)
FEED = WorkerSnapshot("market", 2, managed=True)


@pytest.mark.parametrize("action", ["cancel", "expire", "resume"])
def test_pause_withdrawal(tmp_path, action):
    """Let a confirmed withdrawal free the slot but retain first-dispatch evidence.

    :param tmp_path: Private Scheduler journal.
    :param action: Outcome while dispatch is paused.
    :returns: None.
    """
    path = tmp_path / "withdraw.sqlite"
    spec = replace(make_seed(tmp_path).tasks[0], deadline=OPEN + MINUTE, retries=1)
    with ServiceRuntime(path) as engine:
        engine.commit_inputs(OPEN, FEED, spec)
        evidence = engine.overview.history.dispatches[1]
        pause = MaintenanceControl(True, 4, OPEN)
        engine.commit_inputs(
            OPEN,
            pause,
            WorkerUpdate(1, "market", 1, None),
            WorkerSnapshot("spare", 1, managed=True),
        )
        assert not engine.list_bindings("market") and not engine.list_bindings("spare")
        assert engine.executions[1].worker is None and engine.executions[1].dispatch_seq == 1
        assert engine.tasks[spec.key].state == "Ready"
    with ServiceRuntime(path) as engine:
        assert engine.maintenance == pause
        cutoff = OPEN + MINUTE
        engine.commit_inputs(cutoff, WorkerSnapshot("spare", 1, managed=True))
        assert not engine.executions[1].worker
        if action == "cancel":
            engine.commit_inputs(cutoff, TaskControl(spec.key, ControlAction.CANCEL))
        if action == "expire":
            cutoff += timedelta.resolution
            engine.advance_clock(cutoff)
        engine.commit_inputs(cutoff, MaintenanceControl(False, engine.read_revision() + 2, cutoff))
        final = engine.executions[1]
        assert engine.overview.history.dispatches == {1: evidence} and final.started_at is None
        assert engine.tasks[spec.key].retries_used == 0 and engine.tasks[spec.key].attempts == [1]
        if action == "resume":
            assert (final.worker, final.dispatch_seq, final.dispatched_at) == ("spare", 2, cutoff)
        else:
            assert final.dispatch_seq == 1 and final.worker is None
            assert final.outcome == ("Cancelled" if action == "cancel" else "Overdue")


FAULT = """
import os,sys
sys.path[:0]=sys.argv[1:3]
from pathlib import Path
from datetime import UTC,datetime,timedelta
from rpc_examples import make_seed
from dataclasses import replace
from seedrail_scheduler.domain.execution_records import ExecutionStarted,WorkerSnapshot
from seedrail_scheduler.store.service_runtime import ServiceRuntime
at = datetime(2026,2,6,8,59,tzinfo=UTC)
engine=ServiceRuntime(Path("runtime.sqlite"))
task=replace(make_seed(Path.cwd()).tasks[0],retries=2,retry_delay=timedelta(minutes=5),deadline=at+timedelta(minutes=int(sys.argv[3])))
engine.commit_inputs(at,WorkerSnapshot("market",2,managed=True),task)
engine.commit_inputs(at,ExecutionStarted(1))
os._exit(70)
"""


@pytest.mark.parametrize("window", [10, 11])
def test_replay_delayed_failure(tmp_path, window):
    """Receive a 09:00 failure at 09:10 with an inclusive or expired start window.

    :param tmp_path: Test-owned durable journal.
    :param window: Deadline in minutes since 08:59.
    :returns: None.
    """
    crashed = subprocess.run(
        [
            sys.executable,
            "-IB",
            "-c",
            FAULT,
            str(Path("src").absolute()),
            str(Path("tests").absolute()),
            str(window),
        ],
        cwd=tmp_path,
        timeout=35,
    )
    assert crashed.returncode == 70
    path = tmp_path / "runtime.sqlite"
    received = OPEN + 11 * MINUTE
    with ServiceRuntime(path) as engine:
        event = WorkerUpdate(
            1,
            "market",
            1,
            ExecutionReport(
                source=engine.source,
                ticket="price-1",
                execution_id=1,
                revision=2,
                accepted_at=OPEN,
                started_at=OPEN,
                finished_at=OPEN + MINUTE,
                exit_code=2,
                reason="exit",
            ),
        )
        engine.commit_inputs(received, FEED, event)
        assert engine.executions[1].finished_at == OPEN + MINUTE
        assert engine.executions[1].outcome == "Failure"
        assert engine.tasks[engine.executions[1].key].retries_used == 1
        retry = engine.executions[2]
        assert retry.state == ("Overdue" if window == 10 else "Ready")
        assert retry.dispatched_at == (None if window == 10 else received)
        assert {
            note.execution_id
            for note in engine.current_frame.notifications
            if note.topic == "instance.run_failed"
        } == {1}
        engine.commit_inputs(received, event)
        assert not engine.current_frame.notifications and len(engine.executions) == 2
        if window == 10:
            engine.commit_inputs(received, TaskControl(retry.key, ControlAction.FORCE_RERUN))
            assert engine.executions[3].forced_rerun
            forced = event.report.model_copy(
                update={
                    "ticket": "price-3",
                    "execution_id": 3,
                    "accepted_at": received,
                    "started_at": received,
                    "finished_at": received,
                }
            )
            engine.commit_inputs(received, WorkerUpdate(3, "market", 1, forced))
            assert engine.executions[3].outcome == "Failure" and len(engine.executions) == 3
            assert engine.tasks[retry.key].retries_used < engine.tasks[retry.key].spec.retries
    with ServiceRuntime(path) as engine:
        assert set(engine.overview.history.dispatches) == {1, 3 if window == 10 else 2}
        assert engine._db.execute(
            "SELECT count(*) FROM hook_events WHERE topic='instance.run_failed' AND json_extract(payload,'$.execution_id')=1"
        ).fetchone() == (1,)


SWITCH = """
import os,sys
sys.path.insert(0,sys.argv[1])
from pathlib import Path
from seedrail_scheduler.domain.worker_events import ExecutionSuperseded,WorkerSnapshot
from seedrail_scheduler.store.service_runtime import ServiceRuntime
engine = ServiceRuntime(Path("versions.sqlite"))
if sys.argv[2]=="before":
    engine._db.create_function("lose_power",0,lambda:os._exit(75))
    engine._db.execute("CREATE TEMP TRIGGER lose_graph AFTER INSERT ON task_versions "
        "WHEN new.task_instance_version=1 BEGIN SELECT lose_power(); END")
engine.commit_inputs(engine.now,WorkerSnapshot("market",2,managed=True),ExecutionSuperseded(2))
os._exit(76)
"""


@pytest.mark.parametrize("boundary", ["before", "after"])
def test_switch_after_recovery(tmp_path, boundary):
    """Keep an accepted version batch invisible until the last old tree stops.

    :param tmp_path: Scheduler database interrupted between two confirmations.
    :param boundary: Interrupt either side of the transaction activating the new graph.
    :returns: None.
    """
    path = tmp_path / "versions.sqlite"
    sample = make_seed(tmp_path)
    left = sample.tasks[0]
    right = replace(left, key=InstanceKey("rates", OPEN.date()), task_id="rates")
    initial = replace(sample, tasks=(left, right))
    changed = replace(initial, tasks=tuple(replace(item, priority=37) for item in initial.tasks))
    with ServiceRuntime(path) as engine:
        engine.commit_inputs(OPEN, FEED)
        engine.submit_batch("prices", initial, OPEN)
        engine.commit_inputs(OPEN, ExecutionStarted(1), ExecutionStarted(2))
        before = engine.submit_batch("replace", changed, OPEN)
        assert [row["status"] for row in before] == ["waiting_for_stop"] * 2
        engine.commit_inputs(OPEN, ExecutionSuperseded(1))
        assert engine.current_frame.occupied["market"] == 1
    with ServiceRuntime(path) as engine:
        assert engine.submit_batch("replace", changed, OPEN) == before
        assert engine.switching == {left.key, right.key}
        assert all(engine.tasks[k].task_instance_version == 0 for k in engine.switching)
        other = InstanceKey("unrelated", OPEN.date())
        engine.commit_inputs(OPEN, FEED, TaskSpec(other))
        assert engine.executions[3].worker == "market" and engine.tasks[other].active_id == 3
    child = subprocess.run(
        [sys.executable, "-IB", "-c", SWITCH, str(Path("src").absolute()), boundary],
        cwd=tmp_path,
        timeout=45,
    )
    assert child.returncode == (75 if boundary == "before" else 76)
    with ServiceRuntime(path) as engine:
        if boundary == "before":
            assert engine.read_receipts("replace") == before
            assert len(engine.executions) == 3
            assert engine.switching == {left.key, right.key}
            assert all(engine.tasks[k].task_instance_version == 0 for k in engine.switching)
            engine.commit_inputs(OPEN, FEED, ExecutionSuperseded(2))
        assert not engine.switching and len(engine.executions) == 5
        assert all(engine.tasks[k].task_instance_version == 1 for k in (left.key, right.key))
        assert [r["task_instance_version"] for r in engine.read_receipts("replace")] == [1, 1]
        assert [engine.executions[i].outcome for i in (1, 2)] == ["Error", "Error"]
