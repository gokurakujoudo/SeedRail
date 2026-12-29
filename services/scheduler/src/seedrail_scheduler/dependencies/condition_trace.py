"""Explain a frozen tree using the scheduler's own outcome and selection rules."""

from collections.abc import Iterator
from dataclasses import dataclass

from seedrail_contracts.task_definitions import DependencyGroup, InstanceKey, TaskDependency
from seedrail_scheduler.domain.dispatch_observations import CandidateObservation
from seedrail_scheduler.domain.execution_records import DependencyVerdict

from .dependency_evaluation import judge_outcome, select_conditions


@dataclass(frozen=True, slots=True)
class TraceCondition:
    """Identify one occurrence, even when sibling conditions share a key.

    :param path: Zero-based path from the root of the definition.
    :param verdict: Local decision without regard to adoption by ancestors.
    :param settled: Whether every leaf has reached a terminal state.
    :param fields: Operator counts or leaf requirements.
    :param children: Child traces with a flag indicating local selection.
    :param key: Target of a leaf.
    :param observation: Candidate state associated with this leaf.
    """

    path: tuple[int, ...]
    verdict: DependencyVerdict
    settled: bool
    fields: dict[str, object]
    children: tuple[tuple[TraceCondition, bool], ...] = ()
    key: InstanceKey | None = None
    observation: CandidateObservation | None = None

    def walk_conditions(self, used: bool) -> Iterator[tuple[TraceCondition, bool]]:
        """Propagate exclusion from an unused branch down to all its descendants.

        :param used: Whether the parent adopted this branch.
        :yields: Rows in pre-order with final evidence membership.
        """
        yield self, used
        for child, selected in self.children:
            yield from child.walk_conditions(used and selected)


def explain_conditions(
    expr: TaskDependency | DependencyGroup,
    candidates: Iterator[CandidateObservation],
    path: tuple[int, ...] = (),
) -> TraceCondition:
    """Match observations to the original definition in the same traversal order.

    :param expr: One frozen condition.
    :param candidates: Snapshot leaves in declaration order.
    :param path: Position of this subtree.
    :returns: Decision tree suitable for either a current or historical review.
    :raises StopIteration: The snapshot is incomplete.
    """
    if isinstance(expr, TaskDependency):
        item = next(candidates)
        verdict = judge_outcome(expr, None if item.switching else item.state)
        reason = {
            DependencyVerdict.SATISFIED: "matched",
            DependencyVerdict.IMPOSSIBLE: "unmatched",
            DependencyVerdict.WAITING: "pending",
        }[verdict]
        if item.switching:
            reason = "switching"
        elif item.state is None:
            reason = "missing"
        return TraceCondition(
            path,
            verdict,
            verdict != DependencyVerdict.WAITING,
            dict(required=expr.required, reason=reason, correction_count=item.correction_count),
            key=expr.target,
            observation=item,
        )
    children = [
        explain_conditions(child, candidates, (*path, i)) for i, child in enumerate(expr.children)
    ]
    settled = all(child.settled for child in children)
    choice = select_conditions(expr, [child.verdict for child in children], settled)
    selected = set(choice.positions)
    return TraceCondition(
        path,
        choice.verdict,
        settled,
        dict(
            rule=expr.rule, n=choice.required, matched_count=choice.matched, waiting=choice.waiting
        ),
        tuple((child, i in selected) for i, child in enumerate(children)),
    )
