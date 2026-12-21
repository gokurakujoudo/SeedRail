"""Describe one logical instant in a scheduler replay."""

from dataclasses import dataclass, field
from datetime import datetime

from .execution_records import DependencyDecision, SchedulerEvent, TaskExecution
from .task_definitions import InstanceKey, TaskState


@dataclass(frozen=True)
class TaskWakeup:
    """Wake a task at a time boundary or check one specific attempt.

    :param key: Instance to check.
    :param reason: Boundary that scheduled the check.
    :param execution_id: Execution targeted by a timeout.
    :param attempt: Attempt number for a start-window timer.
    """

    key: InstanceKey
    reason: str
    execution_id: int | None = None
    attempt: int = 1


@dataclass(frozen=True)
class StateChange:
    """Explain a change to the state of a logical task.

    :param key: Logical task that changed state.
    :param before: Previously visible instance state.
    :param after: New instance state after aggregation.
    :param reason: Cause of the transition.
    """

    key: InstanceKey
    before: TaskState
    after: TaskState
    reason: str


@dataclass
class SchedulerFrame:
    """Collect events, decisions and worker reservations at one instant.

    :param at: UTC instant shared by this batch.
    :param events: Live inputs collected before processing.
    :param changes: Instance transitions in processing order.
    :param evaluations: Dependency decisions made during this frame.
    :param dispatches: New worker reservations.
    :param reconcile: Attempts requiring worker confirmation.
    :param completed: Attempts closed with their own outcomes.
    :param rejected: Inputs that the scheduler declined to apply.
    :param warnings: Conditions that need operator attention.
    :param occupied: Reserved slots per worker after dispatch.
    :param next_at: Next scheduled event time, if any.
    """

    at: datetime
    events: tuple[SchedulerEvent | TaskWakeup, ...]
    changes: list[StateChange] = field(default_factory=list[StateChange])
    evaluations: dict[InstanceKey, DependencyDecision] = field(
        default_factory=dict[InstanceKey, DependencyDecision]
    )
    dispatches: list[TaskExecution] = field(default_factory=list[TaskExecution])
    reconcile: list[int] = field(default_factory=list[int])
    completed: list[TaskExecution] = field(default_factory=list[TaskExecution])
    rejected: list[str] = field(default_factory=list[str])
    warnings: list[str] = field(default_factory=list[str])
    occupied: dict[str, int] = field(default_factory=dict[str, int])
    next_at: datetime | None = None
