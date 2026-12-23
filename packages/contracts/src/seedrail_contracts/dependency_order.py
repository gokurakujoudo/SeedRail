"""Check the dependency topology before publication and before admission."""

from collections.abc import Iterator, Mapping
from graphlib import CycleError, TopologicalSorter

from .task_definitions import DependencyGroup, InstanceKey, TaskDependency


class DependencyCycle(ValueError):
    """Identify a proven cycle separately from an unresolved external dependency."""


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


def order_tasks(combined: Mapping[InstanceKey, frozenset[InstanceKey]]) -> tuple[InstanceKey, ...]:
    """Sort known definitions, allowing absent parents to bind later.

    :param combined: Complete candidate graph with unresolved edges.
    :returns: Registered keys in stable dependency order.
    :raises DependencyCycle: One or more dependencies form a cycle.
    """
    sorter: TopologicalSorter[InstanceKey] = TopologicalSorter()
    for key in sorted(combined):
        sorter.add(key, *sorted(combined[key]))
    try:
        order = tuple(key for key in sorter.static_order() if key in combined)
    except CycleError as exc:
        raise DependencyCycle(
            f"Cannot register this batch. These tasks form a cycle. {exc.args[1]}"
        ) from exc

    return order
