"""Record dependency evidence, task attempts and simulated worker events."""

from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum

from seedrail_contracts.cascade_requests import CascadeBatch
from seedrail_contracts.control_actions import ControlAction as ControlAction
from seedrail_contracts.control_actions import validate_priority
from seedrail_contracts.historical_seeds import HistoricalWindow
from seedrail_contracts.management_messages import DispatchGuard
from seedrail_contracts.seed_batches import SeedBatch
from seedrail_contracts.task_definitions import (
    CLOSED_STATES,
    DependencyRequirement,
    InstanceKey,
    TaskSpec,
    TaskState,
)
from seedrail_contracts.worker_dispatch import ExecutionReport, StopReason

from .worker_events import DispatchExpired as DispatchExpired
from .worker_events import ExecutionAccepted as ExecutionAccepted
from .worker_events import ExecutionFinished as ExecutionFinished
from .worker_events import ExecutionStarted as ExecutionStarted
from .worker_events import WorkerSnapshot as WorkerSnapshot
from .worker_events import WorkerUpdate as WorkerUpdate


class DependencyVerdict(StrEnum):
    """Describe whether the dependency tree can release a task."""

    SATISFIED = "SATISFIED"
    WAITING = "WAITING"
    IMPOSSIBLE = "IMPOSSIBLE"


@dataclass(frozen=True)
class DependencyEvidence:
    """Capture the upstream attempt and state observed during evaluation.

    :param key: Upstream task evaluated for this condition.
    :param execution_id: Execution supporting its result, if any.
    :param state: Observed upstream state, absent before registration.
    :param task_instance_version: Version that supplied the observed state.
    :param required: Declared result requirement at dispatch.
    :param correction_count: Position of the last observed correction on this attempt.
    """

    key: InstanceKey
    execution_id: int | None
    state: TaskState | None
    required: DependencyRequirement
    task_instance_version: int | None = None
    correction_count: int = 0


@dataclass(frozen=True)
class DependencyDecision:
    """Explain a verdict and identify the attempts that support it.

    :param verdict: Whether this condition permits dispatch.
    :param evidence: Observed inputs supporting the decision.
    :param settled: Whether every nested leaf is terminal.
    :param reason: Explanation for the operator.
    """

    verdict: DependencyVerdict
    evidence: tuple[DependencyEvidence, ...] = ()
    settled: bool = True  # EXACTLY_N must wait for every leaf in a nested group.
    reason: str = ""


@dataclass(frozen=True)
class ResultCorrection:
    """Keep one operator decision independently of the original exit and its time.

    :param principal: Authenticated operator.
    :param at: Scheduler time when the change was accepted.
    :param reason: External reconciliation details or withdrawal explanation.
    :param previous: Effective state before the decision.
    :param state: Effective state after the decision.
    """

    principal: str
    at: datetime
    reason: str
    previous: TaskState
    state: TaskState


@dataclass(frozen=True)
class TaskExecution:
    """Preserve one attempt and the evidence used at dispatch.

    :param execution_id: Unique identifier assigned when the attempt is queued.
    :param key: Logical task that owns the attempt.
    :param attempt: One-based number within this version.
    :param task_instance_version: Immutable definition version used by this attempt.
    :param worker: Worker that reserved a slot, if dispatched.
    :param dispatch_seq: Binding number within this attempt.
    :param stop_reason: Durable stop pending confirmation.
    :param observation: Latest validated Worker evidence.
    :param dispatched_at: Time the scheduler reserved the slot.
    :param inputs: Dependency evidence frozen at dispatch.
    :param queued_at: Time the scheduler created this attempt.
    :param manual_action: Operator override applied to this attempt.
    :param accepted_at: Receipt time reported by the worker.
    :param started_at: Actual start time, if known.
    :param finished_at: Time the scheduler closed this attempt.
    :param outcome: Terminal result of this attempt alone.
    :param exit_code: Original process status, if available.
    :param error: Failure description for infrastructure errors.
    :param state: Current effective state, including operator corrections.
    :param corrections: Ordered record of corrections to this attempt.
    :param share_deadline: Use the recovery round's deadline for automatic retries.
    :param deadline_override: Approved start deadline for this attempt only.
    :param forced_rerun: Whether this attempt must remain single-shot after a hold or release.
    """

    execution_id: int
    key: InstanceKey
    attempt: int
    worker: str | None = None
    dispatched_at: datetime | None = None
    inputs: tuple[DependencyEvidence, ...] = ()
    queued_at: datetime | None = None
    manual_action: ControlAction | None = None
    accepted_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    outcome: TaskState | None = None
    exit_code: int | None = None
    error: str | None = None
    state: TaskState = TaskState.INITIALIZED
    task_instance_version: int = 0
    dispatch_seq: int = 0
    stop_reason: StopReason | None = None
    observation: ExecutionReport | None = None
    corrections: tuple[ResultCorrection, ...] = ()
    deadline_override: datetime | None = None
    share_deadline: bool = False
    forced_rerun: bool = False


@dataclass
class TaskInstance:
    """Track the latest attempt in one activated task definition.

    :param task_instance_version: Zero-based version of this definition.
    :param source: Request that introduced this version.
    :param spec: Resolved definition for this business task.
    :param state: State visible to downstream tasks.
    :param decision: Most recent dependency verdict, if evaluated.
    :param retry_at: Earliest time an automatic retry may start.
    :param retries_used: Automatic retries consumed for the current version.
    :param active_id: Only open execution, if any.
    :param result_id: Execution supporting the visible result, if any.
    :param attempts: Execution IDs in creation order.
    :param manual_revision: Number of accepted operator decisions on this version.
    :param correction_count: Number of corrections on the latest execution.
    :param historical: Whether a historical submission introduced this version.
    :param registered_priority: Original dispatch precedence before any manual revisions.
    :param retry_deadline: Cutoff shared by a recovery round, independent of one-off extensions.
    """

    spec: TaskSpec
    state: TaskState = TaskState.INITIALIZED
    decision: DependencyDecision | None = None
    retry_at: datetime | None = None
    retries_used: int = 0
    active_id: int | None = None
    result_id: int | None = None
    attempts: list[int] = field(default_factory=list[int])
    task_instance_version: int = 0
    source: SeedBatch | None = None
    manual_revision: int = 0
    correction_count: int = 0
    registered_priority: int | None = None
    historical: bool = False
    retry_deadline: datetime | None = None

    def __post_init__(self) -> None:
        """Start scheduling at the supplied initial state.

        :returns: None.
        """
        if self.state == TaskState.INITIALIZED and not self.spec.skip_when:
            self.state = self.spec.initial_state

    def get_phase(self) -> TaskState:
        """Read the scheduler phase from the current attempt.

        :returns: The same state visible to dependent tasks.
        """
        return self.state

    phase = property(get_phase)

    def get_registered_spec(self) -> TaskSpec:
        """Recover the business definition independently of operator priority changes.

        :returns: Original frozen definition to compare with an ordinary Seed.
        """
        if self.registered_priority is None:
            return self.spec
        return replace(self.spec, priority=self.registered_priority)

    def update_phase(self, phase: TaskState, completed: TaskExecution | None = None) -> None:
        """Record the current execution, never inheriting a prior attempt or version.

        :param phase: Scheduling progress, including any delay before a retry.
        :param completed: Attempt closed by this event, if any.
        :returns: None.
        :raises ValueError: The supplied execution belongs to another task or is still open.
        """
        if completed is not None and (
            completed.key != self.spec.key
            or completed.task_instance_version != self.task_instance_version
            or (completed.outcome not in CLOSED_STATES and not completed.corrections)
        ):
            raise ValueError(
                f"Cannot use execution {completed.execution_id} for {self.spec.key}. "
                f"Expected a terminal result for this task, received {completed.outcome} "
                f"for {completed.key} version {completed.task_instance_version}. Expected version {self.task_instance_version}."
            )
        self.state = phase
        self.result_id = completed.execution_id if completed and phase in CLOSED_STATES else None
        self.correction_count = len(completed.corrections) if completed else 0


@dataclass(frozen=True)
class TaskControl:
    """Target a logical task as it stands after worker reports in the same frame.

    :param key: Logical instance selected by the operator.
    :param expected_version: Definition seen by a remote operator.
    :param guarded_binding: Optional Worker binding for a targeted cancellation.
    :param priority: Optional override applied only when the effective value changes.
    :param action: Action to apply after worker reports.
    :param expected_execution_id: Attempt observed before a correction or interruption.
    :param expected_state: Effective state the operator inspected.
    :param expected_correction: Number of corrections the operator saw.
    :param reason: Explanation of any external reconciliation.
    :param principal: Verified identity, or local for embedded execution.
    """

    key: InstanceKey
    action: ControlAction
    expected_version: int | None = None
    priority: int | None = None
    guarded_binding: DispatchGuard | None = None
    expected_execution_id: int | None = None
    expected_state: TaskState | None = None
    expected_correction: int | None = None
    reason: str = ""
    principal: str = "local"

    def __post_init__(self) -> None:
        """Validate the requested action before it can bypass normal scheduling.

        :returns: None.
        :raises ValueError: The action, dispatch guard or requested priority is invalid.
        """
        try:
            object.__setattr__(self, "action", ControlAction(self.action))
        except ValueError as exc:
            raise ValueError(
                f"Unknown action {self.action!r} for {self.key}. "
                "For manual execution, choose Mark as Ready or Force Rerun."
            ) from exc
        if self.guarded_binding and self.action != ControlAction.CANCEL:
            raise ValueError(f"Worker stops require cancel. Received {self.action} for {self.key}.")
        validate_priority(self.action, self.priority)


@dataclass(frozen=True)
class ExecutionSuperseded:
    """Confirm that a new task version has stopped the old execution.

    :param execution_id: Old attempt that can no longer start or run.
    """

    execution_id: int


type SchedulerEvent = (
    WorkerUpdate
    | TaskSpec
    | SeedBatch
    | HistoricalWindow
    | CascadeBatch
    | WorkerSnapshot
    | ExecutionAccepted
    | ExecutionStarted
    | ExecutionFinished
    | DispatchExpired
    | ExecutionSuperseded
    | TaskControl
)
