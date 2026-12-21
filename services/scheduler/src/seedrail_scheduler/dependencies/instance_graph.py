"""Maintain the task graph and validate registration batches."""

from collections import defaultdict
from collections.abc import Iterable, Iterator
from graphlib import CycleError, TopologicalSorter

from seedrail_scheduler.domain.execution_records import (
    TaskInstance,
)
from seedrail_scheduler.domain.task_definitions import (
    DependencyGroup,
    InstanceKey,
    TaskDependency,
    TaskSpec,
)


def iterate_targets(expr: TaskDependency | DependencyGroup | None) -> Iterator[InstanceKey]:
    """Walk the dependency tree in declaration order.

    :param expr: A leaf, a group or no dependencies.
    :yields: Each referenced instance key, including unresolved targets.
    """
    if isinstance(expr, TaskDependency):
        yield expr.target
    elif isinstance(expr, DependencyGroup):
        for child in expr.children:
            yield from iterate_targets(child)


class InstanceGraph:
    """Index registered tasks and unresolved edges in stable topological order."""

    def __init__(self) -> None:
        """Create empty task indexes.

        :returns: None.
        """
        self.tasks: dict[InstanceKey, TaskInstance] = {}
        self.upstream: dict[InstanceKey, frozenset[InstanceKey]] = {}
        self.downstream: dict[InstanceKey, set[InstanceKey]] = defaultdict(set)
        self.order: tuple[InstanceKey, ...] = ()
        self.rank: dict[InstanceKey, int] = {}

    def register_instances(self, specs: Iterable[TaskSpec]) -> set[InstanceKey]:
        """Check the entire batch for cycles before updating the graph.

        Repeated identical definitions have no effect. Missing parents stay
        indexed so a later registration can resolve their edges.

        :param specs: Resolved task definitions in any order.
        :returns: Keys added by this batch.
        :raises ValueError: Definitions conflict or the combined graph has a cycle.
        """
        pending: dict[InstanceKey, TaskInstance] = {}
        for spec in specs:
            previous = self.tasks.get(spec.key) or pending.get(spec.key)
            if previous is None:
                pending[spec.key] = TaskInstance(spec)
            elif previous.spec != spec:
                raise ValueError(
                    f"Cannot register {spec.key}. Another definition already uses this key."
                )
        if not pending:
            return set()

        edges = {k: frozenset(iterate_targets(t.spec.depends)) for k, t in pending.items()}
        combined = self.upstream | edges
        sorter: TopologicalSorter[InstanceKey] = TopologicalSorter()
        for key in sorted(combined):
            sorter.add(key, *sorted(combined[key]))
        try:
            order = tuple(key for key in sorter.static_order() if key in combined)
        except CycleError as exc:
            raise ValueError(
                f"Cannot register this batch. These tasks form a cycle. {exc.args[1]}"
            ) from exc

        self.tasks.update(pending)
        self.upstream = combined
        self.order = order
        self.rank = {key: i for i, key in enumerate(order)}
        for key, parents in edges.items():
            for parent in parents:
                self.downstream[parent].add(key)
        return set(pending)
