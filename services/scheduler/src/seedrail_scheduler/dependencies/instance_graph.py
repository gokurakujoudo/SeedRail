"""Stage immutable revisions and atomically replace live dependency indexes."""

from collections import defaultdict
from collections.abc import Iterable

from seedrail_contracts.dependency_order import iterate_targets, order_tasks
from seedrail_contracts.seed_batches import SeedBatch
from seedrail_contracts.task_definitions import InstanceKey, TaskSpec
from seedrail_scheduler.domain.execution_records import TaskInstance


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

        self.versions: dict[InstanceKey, list[TaskInstance]] = defaultdict(list)

    def plan_changes(self, specs: Iterable[TaskSpec]) -> dict[InstanceKey, TaskSpec]:
        """Validate the complete candidate graph before touching active attempts.

        :param specs: Definitions from one submission.
        :returns: New or materially changed definitions in key order.
        :raises ValueError: The batch conflicts internally or would introduce a cycle.
        """
        submitted: dict[InstanceKey, TaskSpec] = {}
        for spec in specs:
            if submitted.setdefault(spec.key, spec) != spec:
                raise ValueError(
                    f"Cannot register {spec.key}. Another definition in this batch already uses this key."
                )
        changes = {
            key: spec
            for key, spec in sorted(submitted.items())
            if key not in self.tasks or self.tasks[key].get_registered_spec() != spec
        }
        if changes:
            order_tasks(self.upstream | collect_edges(changes))
        return changes

    def activate_changes(
        self, changes: dict[InstanceKey, TaskSpec], source: SeedBatch | None
    ) -> None:
        """Publish a validated batch once all displaced executions have closed.

        :param changes: Keys and definitions reserved by the scheduler.
        :param source: Original file for audit, absent for direct scheduler inputs.
        :returns: None. Past definitions and their attempts remain in version order.
        :raises ValueError: The candidate graph is cyclic.
        """
        combined = self.upstream | collect_edges(changes)
        order = order_tasks(combined)
        for key, spec in changes.items():
            history = self.versions[key]
            task = TaskInstance(spec, task_instance_version=len(history), source=source)
            if history:
                # Only one version can execute, so completion order also breaks all ties.
                task.best_result = history[-1].best_result
            history.append(task)
            self.tasks[key] = task
        self.upstream = combined
        self.order = order
        self.rank = {key: i for i, key in enumerate(order)}
        self.downstream.clear()
        for key, parents in combined.items():
            for parent in parents:
                self.downstream[parent].add(key)


def collect_edges(
    changes: dict[InstanceKey, TaskSpec],
) -> dict[InstanceKey, frozenset[InstanceKey]]:
    """Index all parents of a set of resolved definitions.

    :param changes: Candidate definitions by key.
    :returns: A detached set of logical targets for each key.
    """
    return {key: frozenset(iterate_targets(spec.depends)) for key, spec in changes.items()}
