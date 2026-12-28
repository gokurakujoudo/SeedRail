"""Verify vendor quorums and nested price release rules."""

from itertools import product

import pytest
from scenarios.report_scenario import make_report_key
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    DependencyRule,
    TaskDependency,
    TaskSpec,
    TaskState,
)
from seedrail_scheduler.dependencies.dependency_evaluation import evaluate_dependencies
from seedrail_scheduler.domain.execution_records import DependencyVerdict, TaskInstance


@pytest.mark.parametrize("count", range(1, 5))
def test_exhaustive_truth_table(count):
    """Check every vendor outcome against each price quorum.

    :param count: Number of independent vendors.
    :returns: None.
    :raises AssertionError: The observed dependency result differs from the expected outcome.
    """
    keys = [make_report_key("close_prices", vendor=str(i)) for i in range(count)]
    leaves = tuple(map(TaskDependency, keys))
    for states in product([TaskState.SUCCESS, TaskState.FAILURE, TaskState.RUNNING], repeat=count):
        tasks = {
            k: TaskInstance(TaskSpec(k), scheduler)
            for k, scheduler in zip(keys, states, strict=True)
        }
        hits = states.count(TaskState.SUCCESS)
        open_count = states.count(TaskState.RUNNING)
        groups = [(DependencyRule.ALL, None, count), (DependencyRule.ANY, None, 1)]
        groups.extend(
            (rule, n, n)
            for n in range(count + 1)
            for rule in [DependencyRule.AT_LEAST_N, DependencyRule.EXACTLY_N]
        )
        for rule, n, threshold in groups:
            if rule == DependencyRule.EXACTLY_N:
                expected = (
                    DependencyVerdict.WAITING
                    if open_count
                    else DependencyVerdict.SATISFIED
                    if hits == threshold
                    else DependencyVerdict.IMPOSSIBLE
                )
            elif hits >= threshold:
                expected = DependencyVerdict.SATISFIED
            elif hits + open_count < threshold:
                expected = DependencyVerdict.IMPOSSIBLE
            else:
                expected = DependencyVerdict.WAITING
            result = evaluate_dependencies(DependencyGroup(rule, leaves, n), tasks)
            assert result.verdict == expected, (rule, n, states)
            assert result.settled == (open_count == 0)


def test_nested_exact_waits_for_all_leaves_and_records_failed_evidence():
    """Wait for every provider before deciding whether exactly one source matched.

    :returns: None.
    :raises AssertionError: The observed dependency result differs from the expected outcome.
    """
    a, b, c = map(make_report_key, ("primary", "backup", "manual"))
    tasks = {
        a: TaskInstance(TaskSpec(a), TaskState.SUCCESS),
        c: TaskInstance(TaskSpec(c), TaskState.FAILURE),
    }
    inner = DependencyGroup(DependencyRule.ANY, (TaskDependency(a), TaskDependency(b)))
    outer = DependencyGroup(DependencyRule.EXACTLY_N, (inner, TaskDependency(c)), 1)
    assert evaluate_dependencies(inner, tasks).verdict == DependencyVerdict.SATISFIED
    assert evaluate_dependencies(outer, tasks).verdict == DependencyVerdict.WAITING
    tasks[b] = TaskInstance(TaskSpec(b), TaskState.FAILURE)
    assert evaluate_dependencies(outer, tasks).verdict == DependencyVerdict.SATISFIED
    tasks[c].state = TaskState.SUCCESS
    assert evaluate_dependencies(outer, tasks).verdict == DependencyVerdict.IMPOSSIBLE


def test_default_and_explicit_required_states():
    """Accept a skipped price load only when the dependency permits a skip.

    :returns: None.
    :raises AssertionError: The observed dependency result differs from the expected outcome.
    """
    a = make_report_key("daily_prices")
    tasks = {a: TaskInstance(TaskSpec(a), TaskState.SKIPPED)}
    assert evaluate_dependencies(TaskDependency(a), tasks).verdict == DependencyVerdict.SATISFIED
    assert (
        evaluate_dependencies(TaskDependency(a, TaskState.SUCCESS), tasks).verdict
        == DependencyVerdict.IMPOSSIBLE
    )
    assert (
        evaluate_dependencies(TaskDependency(a, TaskState.SKIPPED), tasks).verdict
        == DependencyVerdict.SATISFIED
    )
    assert (
        evaluate_dependencies(TaskDependency(make_report_key("late")), tasks).verdict
        == DependencyVerdict.WAITING
    )
    with pytest.raises(ValueError):
        TaskDependency(a, TaskState.READY)


def test_settle_pricing_rules():
    """Check pricing release and alert conditions across every effective state.

    :returns: None.
    :raises AssertionError: A recovery or cancellation triggers the wrong branch.
    """
    key = make_report_key("morning_fixing")
    cases = [
        (None, {"Success", "ManuallySucceeded", "Skipped"}),
        ("SuccessGroup", {"Success", "ManuallySucceeded"}),
        ("FailureGroup", {"Failure", "Error", "Overdue", "Abolished"}),
        ("Failure", {"Failure"}),
        (["Failure", "Error", "Failure"], {"Failure", "Error"}),
        ("Cancelled", {"Cancelled"}),
    ]
    pending = {
        "Initialized",
        "Paused",
        "WaitTime",
        "WaitDependency",
        "Ready",
        "Running",
        "Interrupted",
    }
    for state in TaskState:
        tasks = {key: TaskInstance(TaskSpec(key), state)}
        for required, outcomes in cases:
            condition = DependencyGroup(
                DependencyRule.EXACTLY_N, (TaskDependency(key, required),), 1
            )
            decision = evaluate_dependencies(condition, tasks)
            if state in pending:
                assert decision.verdict == "WAITING" and not decision.settled
            else:
                expected = "SATISFIED" if state in outcomes else "IMPOSSIBLE"
                assert decision.verdict == expected and decision.settled
            (fact,) = decision.evidence
            assert fact.key == key and fact.state == state
