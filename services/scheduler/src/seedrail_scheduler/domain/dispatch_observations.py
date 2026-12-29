"""Freeze candidate states independently of the smaller set of dispatch inputs."""

from collections.abc import Mapping, Set
from dataclasses import dataclass

from seedrail_contracts.dependency_order import iterate_targets
from seedrail_contracts.task_definitions import InstanceKey, TaskState

from .execution_records import TaskInstance


@dataclass(frozen=True, slots=True)
class CandidateObservation:
    """Describe one condition in immutable definition order.

    :param state: Actual state at observation, absent for a missing task.
    :param version: Version visible in this frame.
    :param execution_id: Active or closed attempt, even if the condition did not match.
    :param correction_count: Number of corrections already applied.
    :param switching: Whether a pending group replacement prevents use of this result.
    """

    state: TaskState | None
    version: int | None
    execution_id: int | None
    correction_count: int
    switching: bool


def observe_candidates(
    task: TaskInstance,
    tasks: Mapping[InstanceKey, TaskInstance],
    switching: Set[InstanceKey],
) -> tuple[CandidateObservation, ...]:
    """Read all leaves immediately before reservation, including duplicates and bypasses.

    An unused candidate may have started since the task first became ready. Its
    active ID is an observation only and never becomes dispatch evidence here.

    :param task: Version whose frozen dependency tree orders the leaves.
    :param tasks: Current upstream instances.
    :param switching: Keys held for a version change.
    :returns: One immutable observation per condition in declaration order.
    """
    return tuple(
        CandidateObservation(
            upstream.state,
            upstream.task_instance_version,
            upstream.active_id or upstream.result_id,
            upstream.correction_count,
            key in switching,
        )
        if (upstream := tasks.get(key))
        else CandidateObservation(None, None, None, 0, key in switching)
        for key in iterate_targets(task.spec.depends)
    )
