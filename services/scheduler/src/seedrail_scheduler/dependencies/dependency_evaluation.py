"""Evaluate nested dependency rules against current task states."""

from collections.abc import Mapping
from dataclasses import dataclass

from seedrail_contracts.task_definitions import (
    TERMINAL_STATES,
    DependencyGroup,
    DependencyRule,
    InstanceKey,
    TaskDependency,
    TaskState,
)
from seedrail_scheduler.domain.execution_records import (
    DependencyDecision,
    DependencyEvidence,
    DependencyVerdict,
    TaskInstance,
)


def evaluate_dependencies(
    expr: TaskDependency | DependencyGroup | None,
    tasks: Mapping[InstanceKey, TaskInstance],
    switching: frozenset[InstanceKey] = frozenset(),
) -> DependencyDecision:
    """Decide whether current upstream states allow dispatch.

    An exact count requires every leaf to settle, even when an inner
    group already matches. Missing parents can still arrive.

    :param expr: Release condition or no dependencies.
    :param switching: Keys temporarily unavailable during an atomic replacement.
    :param tasks: Current instances indexed by logical key.
    :returns: Verdict, upstream evidence, settlement flag and explanation.
    """
    if expr is None:
        return DependencyDecision(DependencyVerdict.SATISFIED)
    if isinstance(expr, TaskDependency):
        if expr.target in switching:
            return DependencyDecision(
                DependencyVerdict.WAITING,
                (DependencyEvidence(expr.target, None, None, expr.required),),
                False,
                f"Upstream task {expr.target} is changing versions.",
            )
        task = tasks.get(expr.target)
        state = task.state if task else None
        evidence: tuple[DependencyEvidence, ...] = (
            DependencyEvidence(
                expr.target,
                task.result_id if task else None,
                state,
                expr.required,
                task.task_instance_version if task else None,
                task.correction_count if task else 0,
            ),
        )
        verdict = judge_outcome(expr, state)
        if verdict == DependencyVerdict.WAITING:
            return DependencyDecision(
                DependencyVerdict.WAITING,
                evidence,
                False,
                f"Upstream task {expr.target} has not been registered."
                if not task
                else f"Upstream task {expr.target} is still {state}.",
            )
        if verdict == DependencyVerdict.SATISFIED:
            return DependencyDecision(DependencyVerdict.SATISFIED, evidence)
        return DependencyDecision(
            DependencyVerdict.IMPOSSIBLE,
            evidence,
            reason=f"Upstream task {expr.target} ended in {state}. Expected {expr.required or 'SuccessGroup or Skipped'}.",
        )

    results = [evaluate_dependencies(child, tasks, switching) for child in expr.children]
    settled = all(d.settled for d in results)
    choice = select_conditions(expr, [d.verdict for d in results], settled)
    evidence = tuple(e for index in choice.positions for e in results[index].evidence)
    return DependencyDecision(
        choice.verdict,
        evidence,
        settled,
        f"Rule {expr.rule} requires {choice.required}. Matched {choice.matched} of {len(results)} conditions. "
        f"Pending conditions: {choice.waiting}.",
    )


def judge_outcome(expr: TaskDependency, state: TaskState | None) -> DependencyVerdict:
    """Compare the observed state with a resolved leaf requirement.

    :param expr: One condition in the frozen definition.
    :param state: Effective state or no registered upstream.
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
    """

    verdict: DependencyVerdict
    required: int
    matched: int
    waiting: int
    positions: list[int] | range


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
    return ConditionChoice(verdict, required, len(hits), waiting, selected)
