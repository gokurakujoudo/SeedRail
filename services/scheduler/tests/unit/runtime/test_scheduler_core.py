"""Compare event-driven settlement runs against a full graph scan."""

from datetime import timedelta
from random import Random
from time import perf_counter

import pytest
from scenarios.settlement_scenario import DAY, LOCAL_WORKER, OPEN_TIME, make_settlement_key
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    DependencyRule,
    TaskDependency,
    TaskSpec,
    TaskState,
)
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    DependencyVerdict,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
    WorkerSnapshot,
)
from seedrail_scheduler.runtime.scheduler_core import StepScheduler


def replay_period(days):
    """Replay a deferred settlement without sleeping.

    :param days: Calendar days before release.
    :returns: Frames from registration through completion.
    """
    scheduler = StepScheduler()
    start = OPEN_TIME + days * DAY
    scheduler.post_events(
        OPEN_TIME, LOCAL_WORKER, TaskSpec(make_settlement_key(0), not_before=start)
    )
    scheduler.post_events(start, WorkerSnapshot("sim", 8))
    scheduler.post_events(start + timedelta(seconds=1), ExecutionStarted(1))
    scheduler.post_events(start + timedelta(seconds=2), ExecutionFinished(1, 0))
    return scheduler.run_timeline()


def test_time_jumps_and_deterministic_replay():
    """Replay a settlement after short and long gaps in exactly four frames.

    :returns: None.
    :raises AssertionError: The observed schedule differs from the expected outcome.
    """
    for days in [1, 365]:
        start = perf_counter()
        frames = replay_period(days)
        elapsed = perf_counter() - start
        print(f"Gap in days = {days}, {len(frames)} frames in {elapsed * 1000:.3f} ms")
        assert len(frames) == 4
        assert frames == replay_period(days)
        assert frames[0].next_at == OPEN_TIME + days * DAY
        assert frames[1].dispatches[0].execution_id == 1
        assert frames[-1].completed[0].outcome == TaskState.SUCCESS
        assert frames[-1].next_at is None


@pytest.mark.parametrize("seed", [7, 41, 103])
def test_incremental_matches_full_scan(seed):
    """Compare each settlement dispatch with an independent full scan.

    :param seed: Reproducible graph and outcome seed.
    :returns: None.
    :raises AssertionError: The observed schedule differs from the expected outcome.
    """
    # The reference scan never calls the release logic under test.
    rng = Random(seed)
    keys = [make_settlement_key(i) for i in range(80)]
    definitions = {}
    specs = []
    for i, k in enumerate(keys):
        parents = rng.sample(keys[:i], rng.randint(0, min(i, 5)))
        rule = rng.choice(list(DependencyRule))
        n = rng.randint(1, len(parents)) if parents else 0
        definitions[k] = parents, rule, n
        expr = None
        if parents:
            threshold = n if rule in (DependencyRule.EXACTLY_N, DependencyRule.AT_LEAST_N) else None
            expr = DependencyGroup(rule, tuple(map(TaskDependency, parents)), threshold)
        specs.append(TaskSpec(k, expr, expected_exit_codes=[0]))
    rng.shuffle(specs)
    scheduler = StepScheduler()
    scheduler.post_events(OPEN_TIME, WorkerSnapshot("sim", len(keys)), *specs)
    ended = {}
    queued = set()
    for step in range(len(keys) + 1):
        frame = scheduler.step_frame()
        assert not frame.rejected
        expected = set()
        for k, (parents, rule, n) in definitions.items():
            if k in queued:
                continue
            ok = sum(ended.get(p) is True for p in parents)
            remaining = sum(p not in ended for p in parents)
            if not parents:
                ready = True
            elif rule == DependencyRule.ALL:
                ready = ok == len(parents)
            elif rule == DependencyRule.ANY:
                ready = ok > 0
            elif rule == DependencyRule.EXACTLY_N:
                ready = not remaining and ok == n
            else:
                ready = ok >= n
            if ready:
                expected.add(k)
            else:
                assert scheduler.tasks[k].state == TaskState.WAIT_DEPENDENCY
        assert [e.key for e in frame.dispatches] == sorted(expected), (seed, step)
        if not frame.dispatches:
            break
        queued.update(expected)
        for run in frame.dispatches:
            code = rng.choice([0, 0, 1])
            ended[run.key] = not code
            scheduler.post_events(
                frame.at + DAY,
                ExecutionStarted(run.execution_id),
                ExecutionFinished(run.execution_id, code),
            )
    assert scheduler.get_next_time() is None
    assert len(scheduler.executions) == len(keys)
    completed = {e.key for e in scheduler.executions.values() if e.finished_at is not None}
    assert completed == set(ended)
    for key in set(keys) - completed:
        waiting = scheduler.executions[scheduler.tasks[key].active_id]
        assert waiting.state == TaskState.WAIT_DEPENDENCY and waiting.worker is None


def test_nested_any_stays_waiting_then_recovers_with_no_polling():
    """Resume stalled settlement reports when a failed input is rerun.

    :returns: None.
    :raises AssertionError: The observed schedule differs from the expected outcome.
    """
    a, b, x, y = map(make_settlement_key, range(4))
    scheduler = StepScheduler()
    expr = DependencyGroup(DependencyRule.ANY, (TaskDependency(a), TaskDependency(b)))
    upstream = TaskSpec(a, expected_exit_codes=[0])
    scheduler.post_events(
        OPEN_TIME, LOCAL_WORKER, upstream, TaskSpec(x, expr), TaskSpec(y, TaskDependency(a))
    )
    scheduler.step_frame()
    scheduler.post_events(OPEN_TIME, ExecutionStarted(1), ExecutionFinished(1, 1))
    assert scheduler.step_frame().next_at is None
    assert scheduler.tasks[x].decision.verdict == DependencyVerdict.WAITING
    assert scheduler.tasks[y].decision.verdict == DependencyVerdict.IMPOSSIBLE
    assert scheduler.advance_clock(OPEN_TIME + 365 * DAY) == []
    scheduler.post_events(scheduler.now, TaskControl(a, ControlAction.FORCE_RERUN))
    rerun = scheduler.step_frame().dispatches[0].execution_id
    scheduler.post_events(scheduler.now, ExecutionStarted(rerun), ExecutionFinished(rerun, 0))
    assert [d.key for d in scheduler.step_frame().dispatches] == [x, y]


def test_clock_rejects_time_travel():
    """Reject historical inputs and stop when no settlement events remain.

    :returns: None.
    :raises AssertionError: The observed schedule differs from the expected outcome.
    """
    scheduler = StepScheduler()
    scheduler.advance_clock(OPEN_TIME)
    with pytest.raises(ValueError):
        scheduler.post_events(OPEN_TIME - DAY, LOCAL_WORKER)
    with pytest.raises(ValueError):
        scheduler.advance_clock(OPEN_TIME - DAY)
    with pytest.raises(StopIteration):
        scheduler.step_frame()


def test_partition_batch_cycle():
    """Reject a circular reconciliation batch without registering its valid sibling.

    :returns: None.
    :raises AssertionError: The invalid batch leaves part of the queue behind.
    """
    scheduler = StepScheduler()
    debit, credit, tax = map(make_settlement_key, range(3))
    scheduler.post_events(
        OPEN_TIME,
        TaskSpec(debit, TaskDependency(credit)),
        TaskSpec(credit, TaskDependency(debit)),
        TaskSpec(tax),
    )
    frame = scheduler.step_frame()
    assert "cycle" in frame.rejected[0] and debit.task_instance_id in frame.rejected[0]
    assert not scheduler.tasks and not scheduler.graph.order and not scheduler.executions


def test_settlement_slot_selection():
    """Keep incompatible partitions queued and expire one after its inclusive cutoff.

    :returns: None.
    :raises AssertionError: A partition starts late or lands on the wrong desk.
    """
    scheduler = StepScheduler()
    euro, yen = map(make_settlement_key, range(2))
    due = OPEN_TIME + DAY
    scheduler.post_events(
        OPEN_TIME,
        WorkerSnapshot("Paris", 1, {"EUR"}),
        WorkerSnapshot("London", 1, {"GBP"}),
        TaskSpec(euro, tags={"EUR"}, not_before=due),
        TaskSpec(yen, tags={"JPY"}, deadline=due),
    )
    first, cutoff, expired = scheduler.advance_clock(due + timedelta.resolution)
    assert not first.dispatches
    assert cutoff.dispatches[0].worker == "Paris"
    assert cutoff.dispatches[0].key == euro
    assert expired.changes[0].key == yen
    assert scheduler.tasks[yen].state == TaskState.OVERDUE


def test_dispatch_late_bound_partition():
    """Release a pending report only after the missing settlement record arrives.

    :returns: None.
    :raises AssertionError: The unresolved report dispatches before settlement.
    """
    scheduler = StepScheduler()
    source, report = map(make_settlement_key, range(2))
    scheduler.post_events(OPEN_TIME, LOCAL_WORKER, TaskSpec(report, TaskDependency(source)))
    assert not scheduler.step_frame().dispatches
    scheduler.post_events(OPEN_TIME, TaskSpec(source))
    dispatched = scheduler.step_frame().dispatches[0]
    assert dispatched.key == source
    eid = dispatched.execution_id
    scheduler.post_events(OPEN_TIME, ExecutionStarted(eid), ExecutionFinished(eid, 0))
    assert scheduler.step_frame().dispatches[0].key == report


def test_seed_waiting_import_once():
    """Create one execution at seed time and reuse it through normal release and dispatch.

    :returns: None.
    :raises AssertionError: Duplicate seeds or dispatch change the first execution's identity.
    """
    scheduler = StepScheduler()
    key = make_settlement_key("opening")
    spec = TaskSpec(key, not_before=OPEN_TIME + DAY)
    scheduler.post_events(OPEN_TIME, spec, spec)
    assert not scheduler.step_frame().dispatches
    task = scheduler.tasks[key]
    (eid,) = task.attempts
    assert task.active_id == eid
    assert scheduler.executions[eid].state == TaskState.WAIT_TIME
    scheduler.post_events(OPEN_TIME, spec)
    assert not scheduler.step_frame().changes
    assert scheduler.step_frame().at == OPEN_TIME + DAY
    assert scheduler.executions[eid].state == TaskState.READY
    assert scheduler.executions[eid].dispatched_at is None
    scheduler.post_events(scheduler.now, LOCAL_WORKER)
    (attempt,) = scheduler.step_frame().dispatches
    assert attempt.execution_id == eid and attempt.queued_at == OPEN_TIME
    scheduler.post_events(scheduler.now, ExecutionStarted(eid))
    scheduler.step_frame()
    assert scheduler.executions[eid].state == TaskState.RUNNING
    scheduler.post_events(scheduler.now, ExecutionFinished(eid, 0))
    scheduler.step_frame()
    scheduler.post_events(scheduler.now, spec)
    assert not scheduler.step_frame().dispatches
    assert scheduler.executions[eid].state == TaskState.SUCCESS
    assert task.attempts == [eid] and task.active_id is None


@pytest.mark.parametrize("cancel_first", [True, False])
def test_cancel_settlement_during_retry_creation(cancel_first):
    """Cancel the settlement instance when the bank reports a failure in the same frame.

    :param cancel_first: Whether the operator input arrives before the bank report.
    :returns: None.
    :raises AssertionError: Arrival order changes the outcome or a cancelled retry starts.
    """
    scheduler = StepScheduler()
    key = make_settlement_key("bank")
    ledger = TaskSpec(key, expected_exit_codes=[0], retries=1, retry_delay=DAY)
    scheduler.post_events(OPEN_TIME, LOCAL_WORKER, ledger)
    scheduler.step_frame()
    scheduler.post_events(OPEN_TIME, ExecutionStarted(1))
    scheduler.step_frame()
    events = (TaskControl(key, ControlAction.CANCEL), ExecutionFinished(1, 2))
    scheduler.post_events(
        OPEN_TIME + timedelta(minutes=1), *(events if cancel_first else events[::-1])
    )
    frame = scheduler.step_frame()
    assert not frame.rejected and not frame.dispatches and frame.next_at is None
    assert [(e.execution_id, e.outcome) for e in frame.completed] == [
        (1, TaskState.FAILURE),
        (2, TaskState.CANCELLED),
    ]
    assert scheduler.executions[2].dispatched_at is None
    task = scheduler.tasks[key]
    assert task.state == TaskState.CANCELLED and task.result_id == 2 and task.active_id is None
