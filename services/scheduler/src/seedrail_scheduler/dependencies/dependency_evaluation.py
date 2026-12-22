"""Evaluate nested dependency rules against current task states."""

from collections.abc import Mapping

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
                (
                    task.best_result.task_instance_version
                    if task.best_result and state in TERMINAL_STATES
                    else task.task_instance_version
                )
                if task
                else None,
            ),
        )
        if state not in TERMINAL_STATES:
            return DependencyDecision(
                DependencyVerdict.WAITING,
                evidence,
                False,
                f"Upstream task {expr.target} has not been registered."
                if not task
                else f"Upstream task {expr.target} is still {state}.",
            )
        ok = (
            state == expr.required
            if expr.required is not None
            else state in (TaskState.SUCCESS, TaskState.SKIPPED)
        )
        if ok:
            return DependencyDecision(DependencyVerdict.SATISFIED, evidence)
        return DependencyDecision(
            DependencyVerdict.IMPOSSIBLE,
            evidence,
            reason=f"Upstream task {expr.target} ended in {state}. Expected {expr.required or 'Success or Skipped'}.",
        )

    results = [evaluate_dependencies(child, tasks, switching) for child in expr.children]
    hits = [d for d in results if d.verdict == DependencyVerdict.SATISFIED]
    waiting = [d for d in results if d.verdict == DependencyVerdict.WAITING]
    settled = all(d.settled for d in results)
    required = {DependencyRule.ALL: len(results), DependencyRule.ANY: 1}.get(expr.rule, expr.n or 0)
    exact = expr.rule == DependencyRule.EXACTLY_N
    if exact and not settled:
        verdict = DependencyVerdict.WAITING
    elif len(hits) == required or (not exact and len(hits) > required):
        verdict = DependencyVerdict.SATISFIED
    elif exact or len(hits) + len(waiting) < required:
        verdict = DependencyVerdict.IMPOSSIBLE
    else:
        verdict = DependencyVerdict.WAITING
    # Record only the required matches in declaration order for early release.
    selected = hits[:required] if verdict == DependencyVerdict.SATISFIED and not exact else results
    evidence = tuple(e for result in selected for e in result.evidence)
    return DependencyDecision(
        verdict,
        evidence,
        settled,
        f"Rule {expr.rule} requires {required}. Matched {len(hits)} of {len(results)} conditions. "
        f"Pending conditions: {len(waiting)}.",
    )
