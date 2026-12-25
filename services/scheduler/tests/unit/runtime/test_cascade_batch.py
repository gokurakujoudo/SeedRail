"""Recover a late fund valuation without invalidating unrelated dispatches."""

from dataclasses import replace
from datetime import timedelta

from scenarios.cash_scenario import BALANCE, CASH_WORKER, CUTOFF, MINUTE
from scenarios.settlement_scenario import make_settlement_key
from seedrail_contracts.cascade_requests import CascadeBatch, RecoveryItem
from seedrail_contracts.task_definitions import TaskDependency, TaskSpec, TaskState
from seedrail_contracts.worker_dispatch import ExecutionReport
from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted
from seedrail_scheduler.domain.worker_events import WorkerSnapshot, WorkerUpdate
from seedrail_scheduler.runtime.scheduler_core import StepScheduler
from seedrail_scheduler.store.service_runtime import ServiceRuntime


def test_interrupt_prices():
    """Hold the entire repair until an outstanding process is known to have stopped.

    :returns: None.
    :raises AssertionError: Old prices leak to a new settlement or a job runs twice.
    """
    engine = StepScheduler()
    price = make_settlement_key("prices")
    engine.post_events(
        CUTOFF,
        CASH_WORKER,
        TaskSpec(price),
        TaskSpec(BALANCE, TaskDependency(price), deadline=CUTOFF + MINUTE),
    )
    eid = engine.step_frame().dispatches[0].execution_id
    engine.post_events(CUTOFF, ExecutionStarted(eid))
    engine.step_frame()
    wait = engine.tasks[BALANCE].active_id
    assert wait
    batch = CascadeBatch(
        "alice",
        "repair",
        "approved",
        (
            RecoveryItem(eid, TaskState.RUNNING, False, None),
            RecoveryItem(wait, TaskState.WAIT_DEPENDENCY, False, CUTOFF + 3 * MINUTE),
        ),
    )
    engine.post_events(CUTOFF, batch)
    frame = engine.step_frame()
    assert frame.stop_requests == [eid] and frame.occupied["cash-desk"] == 1
    assert engine.tasks[BALANCE].active_id == wait
    engine.post_events(CUTOFF + MINUTE, ExecutionFinished(eid, 0))
    result = engine.step_frame()
    assert engine.cascades["alice", "repair"].status == "refresh"
    assert engine.executions[eid].outcome == TaskState.SUCCESS
    assert result.dispatches[0].execution_id == wait
    assert len(engine.executions) == 2


def test_resume_stopped_batch(tmp_path):
    """Wait across restart for two confirmations and fence duplicate receipts.

    :param tmp_path: Isolated settlement journal.
    :returns: None.
    :raises AssertionError: A partial stop publishes new work or bypasses the extended cutoff.
    """
    db = tmp_path / "repairs.sqlite"
    first, second = make_settlement_key("currency"), make_settlement_key("prices")
    desk = WorkerSnapshot("feeds", 2, managed=True)
    extended = CUTOFF + 4 * MINUTE
    with ServiceRuntime(db) as engine:
        engine.commit_inputs(
            CUTOFF,
            desk,
            *(
                TaskSpec(
                    k,
                    deadline=CUTOFF + MINUTE,
                    expected_exit_codes=(0,),
                    retries=1,
                    retry_delay=MINUTE,
                )
                for k in (first, second)
            ),
        )
        engine.commit_inputs(CUTOFF, ExecutionStarted(1), ExecutionStarted(2))
        command = CascadeBatch(
            "alice",
            "correct",
            "signed",
            (
                RecoveryItem(1, TaskState.RUNNING, False, extended),
                RecoveryItem(2, TaskState.RUNNING, True, extended),
            ),
        )
        stops = [
            WorkerUpdate(
                i,
                "feeds",
                1,
                ExecutionReport(
                    source=engine.source,
                    execution_id=i,
                    ticket=str(i),
                    accepted_at=CUTOFF,
                    started_at=CUTOFF,
                    finished_at=CUTOFF + MINUTE,
                    reason="interrupt",
                ),
            )
            for i in (1, 2)
        ]
        engine.commit_inputs(CUTOFF, command, command)
        engine.commit_inputs(CUTOFF + MINUTE, stops[0])
        assert engine.tasks[first].state == TaskState.INTERRUPTED
        assert engine.current_frame.occupied["feeds"] == 1
        assert (
            engine.cascades["alice", "correct"].status == "waiting" and len(engine.executions) == 2
        )
    with ServiceRuntime(db) as engine:
        engine.commit_inputs(CUTOFF + 2 * MINUTE, desk, *stops)
        assert engine.cascades["alice", "correct"].results == (3, 4)
        assert engine.tasks[second].state == TaskState.PAUSED
        assert engine.executions[3].dispatch_seq == 1 and engine.executions[4].dispatch_seq == 0
        engine.commit_inputs(CUTOFF + 2 * MINUTE, ExecutionStarted(3), ExecutionFinished(3, 1))
        retry = engine.executions[5]
        assert (
            retry.deadline_override == extended
            and engine.tasks[first].retry_at == CUTOFF + 3 * MINUTE
        )
        engine.commit_inputs(
            CUTOFF + 3 * MINUTE, command, *stops, replace(command, request_id="late")
        )
        assert engine.cascades["alice", "late"].status == "refresh"
        assert engine.executions[5].worker == "feeds" and engine.tasks[second].active_id == 4
    with ServiceRuntime(db) as engine:
        assert engine.cascades["alice", "correct"].results == (3, 4)
        assert len(engine.executions) == 5 and engine.executions[1].outcome == TaskState.INTERRUPTED


def test_delay_stale_cutoff():
    """Preserve a pending attempt through an extension and ignore the old timer.

    :returns: None.
    :raises AssertionError: A task starts after expiry or receives an extra attempt.
    """
    engine = StepScheduler()
    engine.post_events(CUTOFF, TaskSpec(BALANCE, deadline=CUTOFF + MINUTE))
    engine.step_frame()
    until = CUTOFF + 3 * MINUTE
    engine.post_events(
        CUTOFF,
        CascadeBatch("bob", "extend", "ok", (RecoveryItem(1, TaskState.READY, False, until),)),
    )
    assert engine.step_frame().next_at == until + timedelta.resolution
    engine.step_frame()
    assert engine.tasks[BALANCE].state == TaskState.OVERDUE
    assert engine.tasks[BALANCE].attempts == [1]


def test_defer_pending_order():
    """Do not lose a ready order if the price feed ends before its stop.

    :returns: None.
    :raises AssertionError: A held instruction disappears or uses the new deadline.
    """
    engine = StepScheduler()
    price = make_settlement_key("prices")
    engine.post_events(CUTOFF, CASH_WORKER, TaskSpec(price, priority=9000), TaskSpec(BALANCE))
    first = engine.step_frame().dispatches[0].execution_id
    order = engine.tasks[BALANCE].active_id
    engine.post_events(CUTOFF, ExecutionStarted(first))
    engine.step_frame()
    batch = CascadeBatch(
        "alice",
        "renew",
        "approved",
        (
            RecoveryItem(first, TaskState.RUNNING, False, None),
            RecoveryItem(order, TaskState.READY, True, CUTOFF + 3 * MINUTE),
        ),
    )
    engine.post_events(CUTOFF, batch)
    engine.step_frame()
    engine.post_events(CUTOFF + MINUTE, ExecutionFinished(first, error="price feed offline"))
    assert engine.step_frame().dispatches[0].execution_id == order
    assert engine.executions[order].deadline_override is None
    assert engine.cascades["alice", "renew"].status == "refresh"


def test_revisit_deferred_seed():
    """Process an overlapping import as soon as a paused replacement releases the key.

    :returns: None.
    :raises AssertionError: The later submission waits forever without an external clock.
    """
    engine = StepScheduler()
    original = TaskSpec(BALANCE)
    engine.post_events(CUTOFF, CASH_WORKER, original)
    eid = engine.step_frame().dispatches[0].execution_id
    engine.post_events(CUTOFF, ExecutionStarted(eid))
    engine.step_frame()
    item = RecoveryItem(eid, TaskState.RUNNING, True, None)
    engine.post_events(CUTOFF, CascadeBatch("bob", "batch", "accepted", (item,)))
    engine.step_frame()
    engine.post_events(CUTOFF, replace(original, priority=7000, initial_state=TaskState.PAUSED))
    engine.step_frame()
    assert engine.has_pending_key(BALANCE)
    engine.post_events(CUTOFF, ExecutionFinished(eid, 0))
    assert engine.step_frame().next_at is None
    assert not engine.has_pending_key(BALANCE)
    assert engine.tasks[BALANCE].spec.priority == 7000
    assert engine.tasks[BALANCE].state == TaskState.PAUSED
