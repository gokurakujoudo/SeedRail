"""Replay exit policies, repeated dependencies and corrections at Friday close."""

from datetime import UTC, datetime, timedelta

import pytest
from scenarios.pricing_scenario import FRIDAY, LOCAL_WORKER, MINUTE, send_events
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    DependencyRule,
    InstanceKey,
    TaskDependency,
    TaskSpec,
    TaskState,
)
from seedrail_scheduler.dependencies.condition_trace import explain_conditions
from seedrail_scheduler.dependencies.dependency_evaluation import evaluate_dependencies
from seedrail_scheduler.domain.dispatch_observations import CandidateObservation
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    DependencyVerdict,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
    TaskInstance,
)
from seedrail_scheduler.domain.status_events import resolve_completion
from seedrail_scheduler.runtime.scheduler_core import StepScheduler
from unit.runtime.test_live_feedback import HOST, KEY, make_update, send_frame

LIMITS = InstanceKey('fund_nav("UK").check_limits', FRIDAY)
PUBLISH = InstanceKey('fund_nav("UK").publish_nav', FRIDAY)
ROLLOVER = InstanceKey('fund_nav("UK").seeder', FRIDAY)
CHECK = datetime(2026, 12, 18, 16, 55, tzinfo=UTC)


def test_correct_retry_without_replacing_evidence() -> None:
    """Retain two checks on one corrected result and ignore the late first attempt.

    :returns: None.
    :raises AssertionError: A stale report releases NAV or the two inputs collapse into one.
    """
    rule = DependencyGroup(
        DependencyRule.EXACTLY_N,
        (TaskDependency(LIMITS), TaskDependency(LIMITS, "SuccessGroup")),
        2,
    )
    engine = StepScheduler()
    check = TaskSpec(LIMITS, retries=1, retry_delay=MINUTE, expected_exit_codes=[0])
    start = send_events(engine, CHECK, LOCAL_WORKER, check, TaskSpec(PUBLISH, rule))
    first = start.dispatches[0].execution_id
    failed = send_events(engine, CHECK, ExecutionStarted(first), ExecutionFinished(first, 2))
    assert failed.completed[0].outcome == TaskState.FAILURE and not failed.dispatches
    assert failed.occupied == {"local": 0} and failed.next_at == CHECK + MINUTE
    task = engine.tasks[LIMITS]
    retry = task.active_id
    assert retry is not None and retry != first and task.attempts == [first, retry]
    assert task.state == TaskState.WAIT_TIME and task.result_id is None
    late = send_events(engine, CHECK + timedelta(seconds=10), ExecutionFinished(first, 0))
    assert not late.completed and not late.dispatches and task.active_id == retry
    assert (
        engine.executions[first].exit_code == 2 and engine.tasks[PUBLISH].state == "WaitDependency"
    )
    assert engine.step_frame().dispatches[0].execution_id == retry
    now = CHECK + MINUTE
    final = send_events(engine, now, ExecutionStarted(retry), ExecutionFinished(retry, 2))
    assert not final.dispatches and task.result_id == retry and task.state == TaskState.FAILURE
    decision = engine.tasks[PUBLISH].decision
    assert decision and decision.verdict == DependencyVerdict.IMPOSSIBLE and decision.settled

    correction = TaskControl(
        LIMITS,
        ControlAction.MARK_AS_SUCCESS,
        expected_version=0,
        expected_execution_id=retry,
        expected_state=TaskState.FAILURE,
        expected_correction=0,
        reason="The desk reconciled Friday's limits with the custodian.",
        principal="nav-ops",
    )
    released = send_events(engine, now, correction)
    (job,) = released.dispatches
    assert job.key == PUBLISH and released.occupied == {"local": 1}
    original = engine.executions[retry]
    assert original.exit_code == 2 and original.outcome == TaskState.FAILURE
    assert task.state == original.state == TaskState.MANUALLY_SUCCEEDED
    assert [item.required for item in job.inputs] == [None, "SuccessGroup"]
    for item in job.inputs:
        assert item.key == LIMITS and item.execution_id == retry and item.correction_count == 1
        assert item.task_instance_version == 0 and item.state == task.state
    observations = released.observations[job.execution_id]
    assert observations == (CandidateObservation(task.state, 0, retry, 1, False),) * 2
    trace = explain_conditions(rule, iter(observations))
    assert trace.settled and trace.verdict == DependencyVerdict.SATISFIED
    assert [(row.path, used) for row, used in trace.walk_conditions(True)] == [
        ((), True),
        ((0,), True),
        ((1,), True),
    ]


def test_switching_cannot_release() -> None:
    """Block a result that looks valid but belongs to a group being replaced.

    :returns: None.
    :raises AssertionError: An old result survives a pending replacement in live or frozen views.
    """
    expr = TaskDependency(LIMITS)
    old = TaskInstance(TaskSpec(LIMITS), TaskState.SUCCESS, result_id=42, task_instance_version=7)
    changing = evaluate_dependencies(expr, {LIMITS: old}, frozenset({LIMITS}))
    assert not changing.settled and changing.verdict == DependencyVerdict.WAITING
    assert changing.evidence[0].execution_id is None and changing.evidence[0].state is None
    snapshot = CandidateObservation(old.state, 7, 42, 0, True)
    trace = explain_conditions(expr, iter([snapshot]))
    assert not trace.settled and trace.verdict == changing.verdict
    assert trace.fields["reason"] == "switching" and trace.observation == snapshot
    assert evaluate_dependencies(expr, {LIMITS: old}).verdict == DependencyVerdict.SATISFIED


@pytest.mark.parametrize(
    "seconds, code, expected",
    [
        (60, 2, TaskState.SUCCESS),
        (61, 2, TaskState.ERROR),
        (60, 3, TaskState.SKIPPED),
        (61, 3, TaskState.ERROR),
    ],
)
def test_exit_at_timeout(seconds: int, code: int, expected: TaskState) -> None:
    """Apply each normal exit policy at the exact timeout and preserve late errors.

    :param seconds: Elapsed time at delivery of both start and finish.
    :param code: An ordinary check returns two or a continuation returns three.
    :param expected: Policy outcome at the boundary or an error after the boundary.
    :returns: None.
    :raises AssertionError: The policy loses the code or overrides a stop.
    """
    engine = StepScheduler()
    spec = (
        TaskSpec(ROLLOVER, task_id="seeder", timeout=MINUTE, expected_exit_codes=[0])
        if code == 3
        else TaskSpec(LIMITS, timeout=MINUTE)
    )
    send_events(engine, CHECK, LOCAL_WORKER, spec)
    result = send_events(
        engine,
        CHECK + timedelta(seconds=seconds),
        ExecutionStarted(1, CHECK),
        ExecutionFinished(1, code),
    )
    (attempt,) = result.completed
    assert attempt.outcome == expected and attempt.exit_code == code
    assert result.occupied == {"local": 0} and engine.tasks[spec.key].state == expected
    if spec.task_id == "seeder":
        stopped, _ = resolve_completion(engine.tasks[ROLLOVER], TaskState.FAILURE, 3, True, "")
        assert stopped == TaskState.CANCELLED


@pytest.mark.parametrize(
    "reason, code, expected",
    [
        ("exit", 2, TaskState.SUCCESS),
        ("exit", 0, TaskState.FAILURE),
        ("exit", 3, TaskState.FAILURE),
        ("launch", None, TaskState.ERROR),
        ("timeout", 2, TaskState.ERROR),
        ("lost", None, TaskState.ERROR),
    ],
)
def test_managed_exit_policy(reason: str, code: int | None, expected: TaskState) -> None:
    """Only normal returns reach the market feed's nonstandard success policy.

    :param reason: Worker termination reason.
    :param code: Actual observed process status, if present.
    :param expected: Final result of the attempt and the task.
    :returns: None.
    :raises AssertionError: An error becomes a success or a raw code is invented.
    """
    engine = StepScheduler()
    send_frame(engine, HOST, TaskSpec(KEY, expected_exit_codes=[2]))
    fact = make_update(reason, code=code, started=reason != "launch")
    frame = send_frame(engine, fact, seconds=10)
    (attempt,) = frame.completed
    assert attempt.outcome == engine.tasks[KEY].state == expected
    assert not frame.rejected and attempt.exit_code == code and frame.occupied == {"A": 0}
