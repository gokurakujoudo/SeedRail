"""Replay Monday fund valuation from Friday's positions through publication."""

import pytest
from scenarios.pricing_scenario import (
    EXCHANGE,
    FRIDAY,
    MINUTE,
    MONDAY,
    OPEN_TIME,
    VENDOR,
    list_dispatches,
    send_events,
)
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    DependencyRule,
    InstanceKey,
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
from seedrail_scheduler.store.sqlite_scheduler import SQLiteScheduler


@pytest.fixture(params=["memory", "sqlite"])
def valuation_runtime(request, tmp_path):
    """Run the original fund scenario against both implementations and check recovery.

    :param request: Engine choice.
    :param tmp_path: Temporary fund registry.
    :yields: A scheduler sharing the same in-memory business rules.
    :raises AssertionError: Reopening the database changes execution history.
    """
    if request.param == "memory":
        yield StepScheduler()
    else:
        db = tmp_path / "fund.db"
        with SQLiteScheduler(db) as store:
            yield store
        with SQLiteScheduler(db) as recovered:
            assert recovered.versions == store.versions
            assert recovered.executions == store.executions
            assert recovered.get_next_time() == store.get_next_time()


@pytest.mark.parametrize("recover", [True, False], ids=["corrected-holdings", "missed-cutoff"])
def test_publish_fund_valuation(recover, valuation_runtime):
    """Publish a fund valuation only after prices and corrected holdings are available.

    :param valuation_runtime: Scheduler implementation for this valuation.
    :param recover: Whether Friday's ledger is corrected before Monday's cutoff.
    :returns: None.
    :raises AssertionError: Dispatch order, worker reservations or audit history diverge.
    """
    fund = "balanced-fund"
    holdings = InstanceKey(f"positions.load_close.{fund}", FRIDAY)
    valuation = InstanceKey(f"nav.calculate_nav.{fund}", MONDAY)
    publication = InstanceKey(f"nav.publish_nav.{fund}", MONDAY)
    prices = DependencyGroup(DependencyRule.ANY, (TaskDependency(EXCHANGE), TaskDependency(VENDOR)))
    inputs = DependencyGroup(DependencyRule.ALL, (TaskDependency(holdings), prices))
    cutoff = OPEN_TIME + 60 * MINUTE

    scheduler = valuation_runtime
    opening = send_events(
        scheduler,
        OPEN_TIME,
        WorkerSnapshot("market", 2, {"prices"}),
        WorkerSnapshot("books", 1, {"positions", "nav"}),
        TaskSpec(publication, TaskDependency(valuation), tags={"nav"}),
        TaskSpec(valuation, inputs, tags={"nav"}, deadline=cutoff),
        TaskSpec(
            holdings, expected_exit_codes=[0], tags={"positions"}, retries=1, retry_delay=5 * MINUTE
        ),
        TaskSpec(EXCHANGE, tags={"prices"}),
        TaskSpec(VENDOR, expected_exit_codes=[0], tags={"prices"}),
    )
    assert opening.occupied == {"books": 1, "market": 2}
    ids = {e.key: e.execution_id for e in opening.dispatches}
    assert set(ids) == {EXCHANGE, VENDOR, holdings}
    send_events(scheduler, OPEN_TIME, *(ExecutionStarted(eid) for eid in ids.values()))
    first = send_events(
        scheduler,
        OPEN_TIME + MINUTE,
        ExecutionFinished(ids[EXCHANGE], 0),
        ExecutionFinished(ids[holdings], 2),
    )
    assert not first.dispatches
    assert scheduler.tasks[valuation].decision.verdict == DependencyVerdict.WAITING
    send_events(scheduler, OPEN_TIME + 2 * MINUTE, ExecutionFinished(ids[VENDOR], 1))
    retry = scheduler.step_frame()
    assert retry.at == OPEN_TIME + 6 * MINUTE and list_dispatches(retry) == [holdings]
    second = retry.dispatches[0].execution_id
    failed = send_events(
        scheduler, retry.at, ExecutionStarted(second), ExecutionFinished(second, 2)
    )
    assert failed.evaluations[valuation].verdict == DependencyVerdict.IMPOSSIBLE
    assert scheduler.tasks[valuation].state == TaskState.WAIT_DEPENDENCY

    correction_time = OPEN_TIME + (20 if recover else 65) * MINUTE
    repair = send_events(
        scheduler, correction_time, TaskControl(holdings, ControlAction.FORCE_RERUN)
    )
    corrected = repair.dispatches[0].execution_id
    result = send_events(
        scheduler,
        correction_time,
        ExecutionStarted(corrected),
        ExecutionFinished(corrected, 0),
        ExecutionFinished(corrected, 0),
    )
    if not recover:
        assert scheduler.tasks[valuation].state == TaskState.OVERDUE
        assert scheduler.tasks[publication].decision.verdict == DependencyVerdict.IMPOSSIBLE
        assert not result.dispatches
        pending = scheduler.executions[scheduler.tasks[publication].active_id]
        assert pending.state == TaskState.WAIT_DEPENDENCY and pending.dispatched_at is None
    else:
        assert list_dispatches(result) == [valuation]
        (calculation,) = result.dispatches
        assert calculation.worker == "books"
        assert [e.execution_id for e in calculation.inputs] == [corrected, ids[EXCHANGE]]
        send_events(scheduler, correction_time, ExecutionAccepted(calculation.execution_id))
        assert scheduler.tasks[valuation].state == TaskState.READY
        publish = send_events(
            scheduler,
            correction_time + MINUTE,
            ExecutionStarted(calculation.execution_id),
            ExecutionFinished(calculation.execution_id, 0),
        )
        assert list_dispatches(publish) == [publication]
        (release,) = publish.dispatches
        assert release.inputs[0].execution_id == calculation.execution_id
        send_events(
            scheduler,
            correction_time + 2 * MINUTE,
            ExecutionStarted(release.execution_id),
            ExecutionFinished(release.execution_id, 0),
        )
        assert scheduler.tasks[publication].state == TaskState.SUCCESS
    assert scheduler.executions[second].exit_code == 2
    assert scheduler.get_next_time() is None
    assert {task.spec.key for task in scheduler.tasks.values() if task.active_id is not None} == (
        set() if recover else {publication}
    )
