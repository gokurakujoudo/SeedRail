"""Keep replacement choices tied to the exact dispatched work on each business day."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from seedrail_contracts.cascade_requests import CascadeBatch, RecoveryItem
from seedrail_contracts.historical_seeds import HistoricalRequest, HistoricalWindow
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.seed_batches import ImportStatus, SeedBatch
from seedrail_contracts.task_definitions import InstanceKey, TaskDependency, TaskSpec, TaskState
from seedrail_scheduler.domain.execution_records import (
    ExecutionFinished,
    ExecutionStarted,
    ExecutionSuperseded,
    WorkerSnapshot,
    WorkerUpdate,
)
from seedrail_scheduler.rpc.history_registration import register_window
from seedrail_scheduler.rpc.runtime_views import RuntimeViews
from seedrail_scheduler.rpc.worker_sessions import WorkerSessions
from seedrail_scheduler.store.service_runtime import ServiceRuntime

GROUP = 'fund_nav("UK")'
FRIDAY = InstanceKey(GROUP + ".calculate_nav", date(2026, 12, 11))
MONDAY = replace(FRIDAY, as_of_date=date(2026, 12, 14))
CHECK = replace(MONDAY, task_instance_id=GROUP + ".mark_positions")
NOW = datetime(2026, 12, 14, 9, 10, tzinfo=UTC)
OPEN = NOW.replace(hour=16, minute=50)
TICK = timedelta(seconds=1)
WORKER = WorkerSnapshot("market", 1, managed=True)
CLOCK = "seedrail_scheduler.rpc.history_registration.datetime"


def make_batch(spec: TaskSpec, name: str) -> SeedBatch:
    """Register one valuation in the UK portfolio.

    :param spec: Resolved task for the selected date.
    :param name: Daily receipt label.
    :returns: Snapshot with the original command and parameters.
    """
    return SeedBatch(
        1,
        name,
        spec.key.as_of_date,
        "fund_nav",
        GROUP,
        "nav.lclcfg",
        (("portfolio", "UK"),),
        (spec,),
        submission_id="desk." + name,
    )


def test_recheck_history_dispatch(tmp_path: Path) -> None:
    """Distinguish a withdrawn reservation from a first wait and a live binding.

    :param tmp_path: Isolated runtime journal.
    :returns: None.
    :raises AssertionError: The old confirmation stops a new dispatch or loses priority data.
    """
    with ServiceRuntime(tmp_path / "runtime.sqlite") as engine, patch(CLOCK) as clock:
        view = RuntimeViews(WorkerSessions(engine), ["market"])
        original = TaskSpec(FRIDAY, task_id="calculate_nav", argv=("nav",), not_before=OPEN)
        engine.commit_inputs(NOW, WORKER, make_batch(original, "original"))
        request = HistoricalRequest(
            days=(make_batch(replace(original, argv=("nav", "v8")), "updated"),),
            grants=("",),
            deadline=OPEN,
        )
        clock.now.return_value = NOW
        first = register_window(view, request)["items"][0]
        assert first["decision"] == "replace" and not first["invalid_window"]
        assert first["execution"] == 1 and first["requires_worker_stop"] is False
        assert first["latest_ever_dispatched"] is False
        item = RecoveryItem(1, TaskState.WAIT_TIME, False, None, priority=8000)
        engine.commit_inputs(NOW, CascadeBatch("ops", "priority", "approved", (item,)))
        before = engine.read_revision()
        plan = register_window(view, request)
        row = plan["items"][0]
        assert row["decision"] == "choose" and row["current_priority"] == 8000
        assert row["before"]["priority"] == row["after"]["priority"] == 3000
        assert row["requires_worker_stop"] is False
        clock.now.return_value = NOW + TICK
        repeated = register_window(view, request)
        assert plan["observed_at"] == NOW and repeated["observed_at"] == NOW + TICK
        assert repeated["confirmation"] == plan["confirmation"]
        assert before == engine.read_revision()
        stale = request.model_copy(
            update=dict(confirmation=plan["confirmation"], selected=(row["key"],))
        )
        clock.now.return_value = OPEN + TICK
        with pytest.raises(ProtocolError, match="history_changed"):
            register_window(view, stale)
        assert not engine.switching and not engine.current_frame.stop_requests
        assert len(engine.executions) == len(engine.versions[FRIDAY]) == 1
        reserved = register_window(view, request)["items"][0]
        assert reserved["execution"] == 1 and reserved["requires_worker_stop"] is True
        assert reserved["latest_ever_dispatched"] is True and reserved["accepted"] is None
        assert engine.current_frame.occupied == {"market": 1}
        engine.commit_inputs(
            OPEN + TICK, replace(WORKER, online=False), WorkerUpdate(1, "market", 1, None)
        )
        withdrawn = register_window(view, request)
        row = withdrawn["items"][0]
        assert row["latest_ever_dispatched"] is True and row["requires_worker_stop"] is False
        assert row["sequence"] == 1 and row["worker"] is None and row["execution"] == 1
        assert engine.current_frame.occupied == {"market": 0}
        register_window(view, stale.model_copy(update=dict(confirmation=withdrawn["confirmation"])))
        assert not engine.current_frame.stop_requests and not engine.switching
        assert engine.executions[1].outcome == TaskState.ERROR
        assert engine.tasks[FRIDAY].state == TaskState.OVERDUE
        assert engine.executions[2].task_instance_version == 1
        latest = register_window(view, request)["items"][0]
        assert latest["current_priority"] == 3000 and latest["latest_execution_id"] == 2
        assert latest["latest_ever_dispatched"] is False and not latest["requires_worker_stop"]


def test_register_at_exact_start(tmp_path: Path) -> None:
    """Apply the accepted replacement before a simultaneous release timer.

    :param tmp_path: A new journal with no other Worker commitments.
    :returns: None.
    :raises AssertionError: The old timer dispatches or the inclusive deadline expires early.
    """
    with ServiceRuntime(tmp_path / "runtime.sqlite") as engine, patch(CLOCK) as clock:
        view = RuntimeViews(WorkerSessions(engine), ["market"])
        spec = TaskSpec(FRIDAY, task_id="calculate_nav", argv=("nav",), not_before=OPEN)
        engine.commit_inputs(NOW, WORKER, make_batch(spec, "original"))
        update = make_batch(replace(spec, argv=("nav", "changed")), "replacement")
        request = HistoricalRequest(days=(update,), grants=("",), deadline=OPEN)
        clock.now.return_value = NOW
        review = register_window(view, request)
        assert review["items"][0]["requires_worker_stop"] is False
        clock.now.return_value = OPEN
        register_window(view, request.model_copy(update={"confirmation": review["confirmation"]}))
        assert not engine.current_frame.stop_requests and not engine.switching
        assert engine.executions[1].outcome == TaskState.ABOLISHED
        assert engine.executions[1].dispatch_seq == 0
        assert [job.execution_id for job in engine.current_frame.dispatches] == [2]
        assert engine.executions[2].dispatched_at == OPEN == engine.tasks[FRIDAY].spec.deadline
        assert engine.current_frame.occupied == {"market": 1}


def test_replace_live_continuation(tmp_path: Path) -> None:
    """Retain the original Seeder until its Worker acknowledges replacement.

    :param tmp_path: Isolated runtime journal.
    :returns: None.
    :raises AssertionError: A duplicate submits twice or a replacement appears as a failure.
    """
    with ServiceRuntime(tmp_path / "runtime.sqlite") as engine, patch(CLOCK) as clock:
        view = RuntimeViews(WorkerSessions(engine), ["market"])
        clock.now.return_value = NOW
        key = replace(FRIDAY, task_instance_id=GROUP + ".seeder")
        spec = TaskSpec(key, task_id="seeder", argv=("continue",), expected_exit_codes=[0])
        engine.commit_inputs(NOW, WORKER, make_batch(spec, "rollover"))
        engine.commit_inputs(NOW, ExecutionStarted(1))
        paused = replace(spec, initial_state=TaskState.PAUSED)
        request = HistoricalRequest(days=(make_batch(paused, "revised"),), grants=("",))
        plan = register_window(view, request)
        (row,) = plan["items"]
        assert row["decision"] == "choose" and row["requires_worker_stop"] is True
        assert row["before"]["argv"] is None and row["after"]["argv"] is None
        confirm = request.model_copy(
            update=dict(confirmation=plan["confirmation"], selected=(row["key"],))
        )
        register_window(view, confirm)
        assert engine.current_frame.stop_requests == [1]
        revision = engine.read_revision()
        with pytest.raises(ProtocolError, match="version_pending"):
            register_window(view, confirm)
        assert engine.read_revision() == revision and engine.tasks[key].active_id == 1
        assert engine.current_frame.occupied == {"market": 1}
        engine.commit_inputs(NOW, ExecutionSuperseded(1))
        old, new = engine.versions[key]
        assert old.state == engine.executions[1].outcome == TaskState.CANCELLED
        assert new.state == TaskState.PAUSED and new.active_id == 2
        assert engine.current_frame.occupied == {"market": 0}
        with pytest.raises(ProtocolError, match="history_changed"):
            register_window(view, confirm)
        assert not engine.switching and not engine.current_frame.stop_requests
        assert len(engine.executions) == 2 and len(engine.versions[key]) == 2


def prepare_active_valuation(engine: ServiceRuntime) -> None:
    """Produce Friday v3, a downstream receipt and an active same-version rerun.

    :param engine: Single-writer service with an empty journal.
    :returns: None. The initial valuation was used by the publication task.
    :raises AssertionError: The selected rerun displaced the original evidence.
    """
    spec = TaskSpec(
        FRIDAY, task_id="calculate_nav", argv=("nav",), retries=2, expected_exit_codes=[0]
    )
    for version in range(3):
        parked = replace(spec, argv=("nav", str(version)), initial_state=TaskState.PAUSED)
        engine.commit_inputs(NOW, HistoricalWindow((make_batch(parked, f"prior{version}"),)))
    engine.commit_inputs(NOW, WORKER, HistoricalWindow((make_batch(spec, "prior3"),)))
    child = TaskSpec(
        replace(FRIDAY, task_instance_id=GROUP + ".publish_nav"),
        TaskDependency(FRIDAY),
        argv=("publish",),
    )
    engine.commit_inputs(NOW, child, ExecutionStarted(4), ExecutionFinished(4, 0))
    assert engine.executions[5].inputs[0].execution_id == 4
    engine.commit_inputs(NOW, ExecutionStarted(5), ExecutionFinished(5, 0))
    rerun = RecoveryItem(4, TaskState.SUCCESS, False, None)
    engine.commit_inputs(NOW, CascadeBatch("ops", "recheck", "approved", (rerun,)))
    engine.commit_inputs(NOW, ExecutionStarted(6))
    assert engine.tasks[FRIDAY].state == TaskState.RUNNING
    assert engine.executions[6].task_instance_version == 3


@pytest.mark.parametrize(
    ("code", "outcome"), [(None, TaskState.ERROR), (0, TaskState.SUCCESS), (2, TaskState.FAILURE)]
)
def test_resume_history_window(tmp_path: Path, code: int | None, outcome: TaskState) -> None:
    """Replay both days atomically even when a natural exit outruns the stop.

    :param tmp_path: Independent journal for a pending historical replacement.
    :param code: Original process exit, or None when the stop completed.
    :param outcome: Result of Friday's v3 rerun.
    :returns: None.
    :raises AssertionError: Capacity is lost, Monday escapes early or prior evidence changes.
    """
    path = tmp_path / "runtime.sqlite"
    with ServiceRuntime(path) as engine, patch(CLOCK) as clock:
        view = RuntimeViews(WorkerSessions(engine), ["market"])
        prepare_active_valuation(engine)
        evidence = engine.executions[5]
        spec = TaskSpec(FRIDAY, task_id="calculate_nav", argv=("nav", "--rounding", "half_even"))
        monday = replace(spec, key=MONDAY, not_before=OPEN, depends=TaskDependency(CHECK))
        request = HistoricalRequest(
            days=(make_batch(spec, "friday"), make_batch(monday, "monday")), grants=("",)
        )
        clock.now.return_value = NOW
        plan = register_window(view, request)
        prior, added = plan["items"]
        assert prior["requires_worker_stop"] is True and prior["execution"] == 6
        assert prior["version"] == 3 and prior["decision"] == "choose"
        assert prior["downstream"] == [GROUP + ".publish_nav"]
        assert added["decision"] == "add" and added["requires_worker_stop"] is False
        assert added["latest_ever_dispatched"] is None and added["current_priority"] is None
        assert not engine.switching and MONDAY not in engine.tasks
        confirm = request.model_copy(
            update=dict(confirmation=plan["confirmation"], selected=(prior["key"],))
        )
        registered = register_window(view, confirm)
        assert registered["submitted"] == ["friday", "monday"]
        assert engine.current_frame.stop_requests == [6] and MONDAY not in engine.tasks
        assert engine.current_frame.occupied == {"market": 1}
    with ServiceRuntime(path) as engine:
        assert engine.switching == {FRIDAY, MONDAY}
        assert MONDAY not in engine.tasks and len(engine.executions) == 6
        assert [job.execution_id for job in engine.list_bindings("market")] == [6]
        for day in ("desk.friday", "desk.monday"):
            assert engine.read_receipts(day)[0]["status"] == ImportStatus.WAITING
        finish = () if code is None else (ExecutionFinished(6, code),)
        engine.commit_inputs(NOW + TICK, WORKER, *finish, ExecutionSuperseded(6))
        frame = engine.current_frame
        assert not engine.switching and not frame.rejected and not frame.stop_requests
        assert {r.key: r.status for r in frame.receipts} == {
            FRIDAY: ImportStatus.REPLACED,
            MONDAY: ImportStatus.ADDED,
        }
        assert engine.executions[6].outcome == engine.versions[FRIDAY][3].state == outcome
        assert engine.executions[6].exit_code == code and 6 not in engine.retry_successors
        assert engine.tasks[FRIDAY].task_instance_version == 4
        assert engine.tasks[MONDAY].task_instance_version == 0
        assert engine.tasks[FRIDAY].attempts == [7] and engine.tasks[MONDAY].attempts == [8]
        assert engine.executions[7].queued_at == engine.executions[8].queued_at == NOW + TICK
        assert [run.execution_id for run in frame.dispatches] == [7]
        assert engine.tasks[MONDAY].state == TaskState.WAIT_TIME and frame.next_at == OPEN
        engine.commit_inputs(NOW + TICK, ExecutionFinished(6, 0), ExecutionSuperseded(6))
        assert not engine.current_frame.receipts and not engine.current_frame.dispatches
        assert engine.executions[6].outcome == outcome and engine.executions[5] == evidence
        assert engine.tasks[FRIDAY].active_id == 7 and len(engine.executions) == 8
        engine.commit_inputs(NOW + TICK, ExecutionStarted(7), ExecutionFinished(7, 0))
        assert engine.current_frame.occupied == {"market": 0}
        assert (
            engine.step_frame().at == OPEN
            and engine.tasks[MONDAY].state == TaskState.WAIT_DEPENDENCY
        )
        engine.commit_inputs(OPEN, TaskSpec(CHECK, argv=("mark",)))
        engine.commit_inputs(OPEN, ExecutionStarted(9), ExecutionFinished(9, 0))
        assert [run.execution_id for run in engine.current_frame.dispatches] == [8]
        assert engine.executions[8].inputs[0].execution_id == 9
        assert engine.executions[5] == evidence and engine.tasks[evidence.key].attempts == [5]
