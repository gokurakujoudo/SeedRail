"""Describe one logical instant in a scheduler replay."""

from dataclasses import dataclass, field
from datetime import datetime

from seedrail_contracts.seed_batches import ImportReceipt
from seedrail_contracts.task_definitions import InstanceKey, TaskState

from .dispatch_observations import CandidateObservation
from .execution_records import DependencyDecision, SchedulerEvent, TaskExecution
from .status_events import StatusEvent
from .worker_events import MaintenanceControl


@dataclass(frozen=True)
class TaskWakeup:
    """Wake a task at a time boundary or check one specific attempt.

    :param key: Instance to check.
    :param reason: Boundary that scheduled the check.
    :param execution_id: Execution targeted by a timeout.
    :param task_instance_version: Definition that owns this timer.
    """

    key: InstanceKey
    reason: str
    execution_id: int | None = None
    task_instance_version: int = 0


@dataclass(frozen=True)
class StateChange:
    """Explain a change to the state of a logical task.

    :param key: Logical task that changed state.
    :param before: Previously visible instance state.
    :param after: Instance state supplied by the latest execution.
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
    :param observations: All candidates for each new execution's first reservation.
    :param reconcile: Attempts requiring worker confirmation.
    :param completed: Attempts closed with their own outcomes.
    :param rejected: Inputs that the scheduler declined to apply.
    :param warnings: Conditions that need operator attention.
    :param occupied: Reserved slots per worker after dispatch.
    :param receipts: Decisions for imported definitions in submission order.
    :param recovered: Attempts created or adjusted by a confirmed recovery.
    :param stop_requests: Dispatched executions awaiting confirmation from their workers.
    :param notifications: Execution and instance events in creation order.
    :param control_errors: One result per control, empty for accepted actions.
    :param next_at: Next scheduled event time, if any.
    :param maintenance: Maintenance decision committed by this frame, if any.
    """

    at: datetime
    events: tuple[SchedulerEvent | TaskWakeup, ...]
    changes: list[StateChange] = field(default_factory=list[StateChange])
    evaluations: dict[InstanceKey, DependencyDecision] = field(
        default_factory=dict[InstanceKey, DependencyDecision]
    )
    dispatches: list[TaskExecution] = field(default_factory=list[TaskExecution])
    observations: dict[int, tuple[CandidateObservation, ...]] = field(
        default_factory=dict[int, tuple[CandidateObservation, ...]]
    )
    reconcile: list[int] = field(default_factory=list[int])
    completed: list[TaskExecution] = field(default_factory=list[TaskExecution])
    rejected: list[str] = field(default_factory=list[str])
    warnings: list[str] = field(default_factory=list[str])
    occupied: dict[str, int] = field(default_factory=dict[str, int])
    receipts: list[ImportReceipt] = field(default_factory=list[ImportReceipt])
    recovered: list[int] = field(default_factory=list[int])
    stop_requests: list[int] = field(default_factory=list[int])
    control_errors: list[str] = field(default_factory=list[str])
    next_at: datetime | None = None
    notifications: list[StatusEvent] = field(default_factory=list[StatusEvent])
    maintenance: MaintenanceControl | None = None
