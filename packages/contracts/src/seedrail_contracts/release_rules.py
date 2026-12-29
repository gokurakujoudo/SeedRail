"""Apply the same release rules to validated definitions, forecasts and dispatches."""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from .task_definitions import (
    TERMINAL_STATES,
    DependencyGroup,
    DependencyRule,
    TaskDependency,
    TaskState,
)


class DependencyVerdict(StrEnum):
    """Describe whether the dependency tree can release a task."""

    SATISFIED = "SATISFIED"
    WAITING = "WAITING"
    IMPOSSIBLE = "IMPOSSIBLE"


def skips_continuation(code: int | None, outcome: TaskState) -> bool:
    """Recognize an inactive group only after the continuation exits normally.

    :param code: Observed process status, absent when no exit was recorded.
    :param outcome: Result after checking for timeout, interruption and other errors.
    :returns: Whether the continuation should record a skip.
    """
    return code == 3 and outcome in (TaskState.SUCCESS, TaskState.FAILURE)


def normal_exit(
    exit_code: int,
    expected_exit_codes: Sequence[int] | None,
    *,
    seeder: bool = False,
) -> TaskState:
    """Classify a confirmed on-time process exit before any retry or manual correction.

    The Scheduler checks replacement stops separately before applying the continuation rule.
    A preview can supply its validated continuation policy directly.

    :param exit_code: Observed or hypothetical normal exit status.
    :param expected_exit_codes: Resolved task policy. Empty or absent accepts any normal exit.
    :param seeder: Apply the reserved continuation policy, including exit code three.
    :returns: Natural success, failure or the inactive continuation's skip.
    :raises ValueError: The continuation lacks its required zero-only policy.
    """
    if seeder and tuple(expected_exit_codes or ()) != (0,):
        raise ValueError("A Seeder continuation requires expected_exit_codes=[0].")
    accepted = not expected_exit_codes or exit_code in expected_exit_codes
    outcome = TaskState.SUCCESS if accepted else TaskState.FAILURE
    if seeder and skips_continuation(exit_code, outcome):
        return TaskState.SKIPPED
    return outcome


def judge_outcome(expr: TaskDependency, state: TaskState | None) -> DependencyVerdict:
    """Compare the observed state with a resolved leaf requirement.

    Use None for an explicitly unsettled input, including an upstream that has
    not registered yet. A forecast missing an assumption must omit its verdict.

    :param expr: One condition in the frozen definition.
    :param state: Effective state or an explicitly unsettled upstream.
    :returns: The same verdict for real-time evaluation and historical explanation.
    """
    if state not in TERMINAL_STATES:
        return DependencyVerdict.WAITING
    if state in expr.get_outcomes():
        return DependencyVerdict.SATISFIED
    return DependencyVerdict.IMPOSSIBLE


@dataclass(frozen=True, slots=True)
class ConditionChoice:
    """Keep direct matches separate from positions contributing to the decision.

    :param verdict: Group outcome.
    :param required: Number of required direct matches.
    :param matched: Actual number of direct matches.
    :param waiting: Number of undecided direct children.
    :param positions: Children contributing evidence in declaration order.
    :param settled: Whether every leaf has settled, independent of an early group verdict.
    """

    verdict: DependencyVerdict
    required: int
    matched: int
    waiting: int
    positions: list[int] | range
    settled: bool = True


def select_conditions(
    expr: DependencyGroup, results: list[DependencyVerdict], settled: bool
) -> ConditionChoice:
    """Select evidence by condition position, including repeated targets.

    :param expr: Resolved group operator and threshold.
    :param results: Ordered direct child outcomes.
    :param settled: Whether every nested leaf has settled.
    :returns: Decision and positions, including negative inputs needed for exact counts.
    """
    hits = [i for i, value in enumerate(results) if value == DependencyVerdict.SATISFIED]
    waiting = results.count(DependencyVerdict.WAITING)
    required = {DependencyRule.ALL: len(results), DependencyRule.ANY: 1}.get(expr.rule, expr.n or 0)
    exact = expr.rule == DependencyRule.EXACTLY_N
    if exact and not settled:
        verdict = DependencyVerdict.WAITING
    elif len(hits) == required or (not exact and len(hits) > required):
        verdict = DependencyVerdict.SATISFIED
    elif exact or len(hits) + waiting < required:
        verdict = DependencyVerdict.IMPOSSIBLE
    else:
        verdict = DependencyVerdict.WAITING
    # Record only the required matches in declaration order for early release.
    selected = (
        hits[:required]
        if verdict == DependencyVerdict.SATISFIED and not exact
        else range(len(results))
    )
    return ConditionChoice(verdict, required, len(hits), waiting, selected, settled)
