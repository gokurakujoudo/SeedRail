"""Record dependency evidence, task attempts and simulated worker events."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from .task_definitions import TERMINAL_STATES, InstanceKey, TaskSpec, TaskState, normalize_instant


class DependencyVerdict(StrEnum):
    """Describe whether the dependency tree can release a task."""

    SATISFIED = "SATISFIED"
    WAITING = "WAITING"
    IMPOSSIBLE = "IMPOSSIBLE"


@dataclass(frozen=True)
class DependencyEvidence:
    """Capture the upstream attempt and state observed during evaluation."""

    key: InstanceKey
    execution_id: int | None
    state: TaskState | None
    required: TaskState | None


@dataclass(frozen=True)
class DependencyDecision:
    """Explain a verdict and identify the attempts that support it."""

    verdict: DependencyVerdict
    evidence: tuple[DependencyEvidence, ...] = ()
    settled: bool = True  # EXACTLY_N must wait for every leaf in a nested group.
    reason: str = ""


@dataclass(frozen=True)
class TaskExecution:
    """Preserve one attempt and the evidence used at dispatch."""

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

    def __post_init__(self) -> None:
        """Show the attempt's own terminal state even if an earlier result ranks higher.

        :returns: None.
        """
        if self.outcome is not None:
            object.__setattr__(self, "state", self.outcome)


@dataclass(frozen=True)
class TaskResult:
    """Bind a terminal outcome to its execution or to a control without an execution."""

    state: TaskState
    execution_id: int | None

    def get_priority(self) -> int:
        """Rank a completed result for the same logical task.

        :returns: Two for success, one for cancellation or a skip, and zero otherwise.
        """
        return {TaskState.SUCCESS: 2, TaskState.CANCELLED: 1, TaskState.SKIPPED: 1}.get(
            self.state, 0
        )


@dataclass
class TaskInstance:
    """Keep the best completed result separate from the current scheduling phase."""

    spec: TaskSpec
    state: TaskState = TaskState.INITIALIZED
    decision: DependencyDecision | None = None
    retry_at: datetime | None = None
    retries_used: int = 0
    active_id: int | None = None
    result_id: int | None = None
    attempts: list[int] = field(default_factory=list)
    has_dispatched: bool = False
    phase: TaskState = field(init=False)
    best_result: TaskResult | None = field(init=False, default=None)

    def __post_init__(self) -> None:
        """Start scheduling at the supplied initial state.

        :returns: None.
        """
        self.phase = self.state
        if self.state in TERMINAL_STATES:
            self.best_result = TaskResult(self.state, self.result_id)

    def update_phase(self, phase: TaskState, completed: TaskExecution | None = None) -> None:
        """Advance the current attempt and keep the best completed execution as evidence.

        Waiting and active work mask all previous outcomes. A terminal phase
        publishes the highest-ranked result, taking the latest on a tie.

        :param phase: Scheduling progress, including any delay before a retry.
        :param completed: Attempt closed by this event, if any.
        :returns: None.
        :raises ValueError: The supplied execution belongs to another task or is still open.
        """
        if completed is not None and (
            completed.key != self.spec.key or completed.outcome not in TERMINAL_STATES
        ):
            raise ValueError(
                f"Cannot use execution {completed.execution_id} for {self.spec.key}. "
                f"Expected a terminal result for this task, received {completed.outcome} "
                f"for {completed.key}."
            )
        self.phase = phase
        outcome = completed.outcome if completed else phase
        if outcome in TERMINAL_STATES:
            candidate = TaskResult(outcome, completed.execution_id if completed else None)
            if (
                self.best_result is None
                or candidate.get_priority() >= self.best_result.get_priority()
            ):
                self.best_result = candidate
        self.state, self.result_id = phase, None
        if phase in TERMINAL_STATES:
            self.state = self.best_result.state
            self.result_id = self.best_result.execution_id


@dataclass(frozen=True)
class WorkerSnapshot:
    """Advertise routing tags, available service and total worker capacity."""

    name: str
    capacity: int
    tags: frozenset[str] = frozenset()
    online: bool = True

    def __post_init__(self):
        """Validate the worker and copy its routing tags.

        :returns: None.
        :raises ValueError: The name is empty or capacity is negative.
        """
        if not self.name or self.capacity < 0:
            raise ValueError(
                f"Provide a worker name and a nonnegative capacity. "
                f"Received name={self.name!r}, capacity={self.capacity}."
            )
        object.__setattr__(self, "tags", frozenset(self.tags))


@dataclass(frozen=True)
class ExecutionAccepted:
    """Confirm receipt without claiming that a process has started."""

    execution_id: int


@dataclass(frozen=True)
class ExecutionStarted:
    """Report a process start, optionally with the actual start time."""

    execution_id: int
    actual_start: datetime | None = None

    def __post_init__(self):
        """Normalize the worker's actual start time when the report arrives late.

        :returns: None.
        :raises ValueError: The reported start time lacks a UTC offset.
        """
        if self.actual_start is not None:
            object.__setattr__(
                self,
                "actual_start",
                normalize_instant(self.actual_start, f"the start of execution {self.execution_id}"),
            )


@dataclass(frozen=True)
class DispatchExpired:
    """Confirm that the command never started before its deadline."""

    execution_id: int


@dataclass(frozen=True)
class ExecutionFinished:
    """Report a process exit code or an execution error."""

    execution_id: int
    exit_code: int | None = None
    error: str | None = None

    def __post_init__(self):
        """Check that the worker supplied exactly one kind of result.

        :returns: None.
        :raises ValueError: The worker supplied both result fields or neither.
        """
        if (self.exit_code is None) == (self.error is None):
            raise ValueError(
                f"Report either an exit code or an error for execution {self.execution_id}. "
                f"Received exit_code={self.exit_code!r}, error={self.error!r}."
            )


class ControlAction(StrEnum):
    """Enumerate supported operator actions."""

    SKIP = "skip"
    CANCEL = "cancel"
    ABOLISH = "abolish"
    MARK_AS_READY = "mark_as_ready"
    FORCE_RERUN = "force_rerun"


@dataclass(frozen=True)
class TaskControl:
    """Apply an operator action to one logical task."""

    key: InstanceKey
    action: ControlAction

    def __post_init__(self) -> None:
        """Validate the requested action before it can bypass normal scheduling.

        :returns: None.
        :raises ValueError: The action does not identify a supported operator command.
        """
        try:
            object.__setattr__(self, "action", ControlAction(self.action))
        except ValueError as exc:
            raise ValueError(
                f"Unknown action {self.action!r} for {self.key}. "
                "For manual execution, choose Mark as Ready or Force Rerun."
            ) from exc


type SchedulerEvent = (
    TaskSpec
    | WorkerSnapshot
    | ExecutionAccepted
    | ExecutionStarted
    | ExecutionFinished
    | DispatchExpired
    | TaskControl
)
