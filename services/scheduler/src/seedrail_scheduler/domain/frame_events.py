"""Describe one logical instant in a scheduler replay."""

from dataclasses import dataclass, field
from datetime import datetime

from .execution_records import DependencyDecision, SchedulerEvent, TaskExecution
from .task_definitions import InstanceKey, TaskState


@dataclass(frozen=True)
class TaskWakeup:
    """Wake a task at a time boundary or check one specific attempt."""

    key: InstanceKey
    reason: str
    execution_id: int | None = None
    attempt: int = 1


@dataclass(frozen=True)
class StateChange:
    """Explain a change to the state of a logical task."""

    key: InstanceKey
    before: TaskState
    after: TaskState
    reason: str


@dataclass
class SchedulerFrame:
    """Collect events, decisions and worker reservations at one instant."""

    at: datetime
    events: tuple[SchedulerEvent | TaskWakeup, ...]
    changes: list[StateChange] = field(default_factory=list)
    evaluations: dict[InstanceKey, DependencyDecision] = field(default_factory=dict)
    dispatches: list[TaskExecution] = field(default_factory=list)
    reconcile: list[int] = field(default_factory=list)
    completed: list[TaskExecution] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    occupied: dict[str, int] = field(default_factory=dict)
    next_at: datetime | None = None
