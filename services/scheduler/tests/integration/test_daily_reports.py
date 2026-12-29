"""Check the inputs that release a weekday report across a weekend."""

import asyncio
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from scenarios.pricing_scenario import LOCAL_WORKER, send_events
from seedrail_contracts.seed_batches import SeedBatch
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
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
)
from seedrail_scheduler.runtime.scheduler_core import StepScheduler
from seedrail_seeder.task_templates import preview_seed
from seedrail_seeder.template_inputs import SeedRequest

FRIDAY = date(2026, 2, 6)
MONDAY = date(2026, 2, 9)
NOW = datetime(2026, 2, 9, 17, tzinfo=UTC)
BOOKS = InstanceKey('custody_positions("UK").close', FRIDAY)
PRICES = InstanceKey('market_prices("UK").close', MONDAY)
REPORT = InstanceKey('daily_reports("UK").publish', MONDAY)


def load_report(day: date = MONDAY, portfolio: str = "UK") -> SeedBatch:
    """Bind the portfolio and a test interpreter to the report template.

    :param day: Requested business date.
    :param portfolio: Portfolio shared by both upstream groups.
    :returns: The report and its paused continuation.
    """
    request = SeedRequest(
        template=Path("tests/scenarios/daily_reports.lclcfg"),
        as_of_date=day,
        parameters={"portfolio": portfolio, "interpreter": sys.executable},
    )
    return asyncio.run(preview_seed(request))


@pytest.mark.parametrize(
    ("held", "available", "other_day"),
    [(BOOKS, PRICES, MONDAY), (PRICES, BOOKS, FRIDAY)],
    ids=["friday-positions", "monday-prices"],
)
def test_wait_for_report_inputs(held: InstanceKey, available: InstanceKey, other_day: date) -> None:
    """Reject the wrong date and a skip, then record the actual successful rerun.

    :param held: Required close absent at registration.
    :param available: Other close that finishes successfully.
    :param other_day: Date with a successful close for the wrong session.
    :returns: None.
    :raises AssertionError: The report starts early or records the wrong evidence.
    """
    engine = StepScheduler()
    other = InstanceKey(held.task_instance_id, other_day)
    first = send_events(
        engine, NOW, LOCAL_WORKER, load_report(), TaskSpec(available), TaskSpec(other)
    )
    issued = {job.key: job.execution_id for job in first.dispatches}
    assert set(issued) == {available, other}
    for eid in issued.values():
        done = send_events(engine, NOW, ExecutionStarted(eid), ExecutionFinished(eid, 0))
        assert not done.dispatches
    report = engine.tasks[REPORT]
    assert report.state == TaskState.WAIT_DEPENDENCY
    assert report.decision and report.decision.verdict == DependencyVerdict.WAITING
    assert engine.tasks[other].state == engine.tasks[available].state == TaskState.SUCCESS

    blocked = send_events(engine, NOW, TaskSpec(held, skip_when=True))
    (skipped,) = blocked.completed
    assert skipped.key == held and skipped.outcome == TaskState.SKIPPED
    assert skipped.worker is None and blocked.occupied == {"local": 0}
    assert not blocked.dispatches and report.state == TaskState.WAIT_DEPENDENCY
    assert report.decision and report.decision.verdict == DependencyVerdict.IMPOSSIBLE
    (rerun,) = send_events(engine, NOW, TaskControl(held, ControlAction.FORCE_RERUN)).dispatches
    assert rerun.key == held and rerun.execution_id != skipped.execution_id
    eid = rerun.execution_id
    released = send_events(engine, NOW, ExecutionStarted(eid), ExecutionFinished(eid, 0))
    (publish,) = released.dispatches
    assert publish.key == REPORT and publish.attempt == 1
    assert len(publish.inputs) == 2
    assert {item.key: item.execution_id for item in publish.inputs} == {
        available: issued[available],
        held: eid,
    }
    assert all(
        item.required == "SuccessGroup" and item.state == TaskState.SUCCESS
        for item in publish.inputs
    )
    assert engine.executions[skipped.execution_id].outcome == TaskState.SKIPPED
    eid = publish.execution_id
    closed = send_events(engine, NOW, ExecutionStarted(eid), ExecutionFinished(eid, 0))
    assert report.state == TaskState.SUCCESS and closed.occupied == {"local": 0}


def test_confirm_friday_positions() -> None:
    """Release the report after a correction while retaining the original exit code.

    :returns: None.
    :raises AssertionError: The correction erases the failure or creates another attempt.
    """
    engine = StepScheduler()
    command = (sys.executable, "-IB", "-c", "raise SystemExit(2)")
    positions = TaskSpec(BOOKS, argv=command, expected_exit_codes=(0,))
    first = send_events(engine, NOW, LOCAL_WORKER, load_report(), positions, TaskSpec(PRICES))
    issued = {job.key: job.execution_id for job in first.dispatches}
    assert set(issued) == {PRICES, BOOKS}
    close, feed = issued[BOOKS], issued[PRICES]
    result = subprocess.run(engine.tasks[BOOKS].spec.argv, timeout=10, check=False)
    assert result.returncode == 2
    blocked = send_events(
        engine,
        NOW,
        ExecutionStarted(close),
        ExecutionStarted(feed),
        ExecutionFinished(close, result.returncode),
        ExecutionFinished(feed, 0),
    )
    assert not blocked.dispatches and engine.tasks[REPORT].state == TaskState.WAIT_DEPENDENCY
    assert engine.tasks[BOOKS].state == TaskState.FAILURE
    correction = TaskControl(
        BOOKS,
        ControlAction.MARK_AS_SUCCESS,
        expected_version=0,
        expected_execution_id=close,
        expected_state=TaskState.FAILURE,
        expected_correction=0,
        reason="Test desk reconciled the Friday statement.",
    )
    (publish,) = send_events(engine, NOW, correction).dispatches
    assert publish.key == REPORT and engine.tasks[BOOKS].attempts == [close]
    original = engine.executions[close]
    assert original.outcome == TaskState.FAILURE and original.exit_code == 2
    assert original.state == TaskState.MANUALLY_SUCCEEDED
    assert len(publish.inputs) == 2
    assert {i.key: (i.execution_id, i.state, i.correction_count) for i in publish.inputs} == {
        PRICES: (feed, TaskState.SUCCESS, 0),
        BOOKS: (close, TaskState.MANUALLY_SUCCEEDED, 1),
    }


def test_roll_weekday_report() -> None:
    """Resolve another portfolio on Tuesday using Monday's positions.

    :returns: None.
    :raises AssertionError: A fixed date or a nonidentity parameter changes the keys.
    """
    tuesday = date(2026, 2, 10)
    report, continuation = load_report(tuesday, "US").tasks
    assert report.key == InstanceKey('daily_reports("US").publish', tuesday)
    assert report.argv[-3:] == ("publish", "US", "2026-02-10")
    assert continuation.argv[3] == "20260211"
    rule = report.depends
    assert isinstance(rule, DependencyGroup) and rule.rule == DependencyRule.ALL
    price, position = rule.children
    assert isinstance(price, TaskDependency) and isinstance(position, TaskDependency)
    assert price.target == InstanceKey('market_prices("US").close', tuesday)
    assert position.target == InstanceKey('custody_positions("US").close', MONDAY)
    assert price.required == position.required == "SuccessGroup"
