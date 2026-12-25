"""Define immutable task inputs and logical business identities."""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum


def normalize_instant(value: datetime, context: str) -> datetime:
    """Convert a scheduling timestamp to UTC.

    :param value: Timestamp with an explicit offset.
    :param context: Operation or field that supplied the timestamp.
    :returns: The same instant in UTC.
    :raises ValueError: The input has no UTC offset.
    """
    if value.utcoffset() is None:
        raise ValueError(f"Specify a time zone for {context}. Received {value!r}.")
    return value.astimezone(UTC)


class TaskState(StrEnum):
    """Track the lifecycle of one logical task across attempts."""

    INITIALIZED = "Initialized"
    PAUSED = "Paused"
    WAIT_TIME = "WaitTime"
    WAIT_DEPENDENCY = "WaitDependency"
    READY = "Ready"
    RUNNING = "Running"
    SUCCESS = "Success"
    FAILURE = "Failure"
    ERROR = "Error"
    OVERDUE = "Overdue"
    CANCELLED = "Cancelled"
    SKIPPED = "Skipped"
    ABOLISHED = "Abolished"


TERMINAL_STATES = frozenset(
    {
        TaskState.SUCCESS,
        TaskState.FAILURE,
        TaskState.ERROR,
        TaskState.OVERDUE,
        TaskState.CANCELLED,
        TaskState.SKIPPED,
        TaskState.ABOLISHED,
    }
)


@dataclass(frozen=True, order=True)
class InstanceKey:
    """Identify one logical task across sources, versions and executions.

    :param task_instance_id: Exact text rendered by this task's ID expression.
    :param as_of_date: Business date independent of scheduler time.
    """

    task_instance_id: str
    as_of_date: date

    def __post_init__(self) -> None:
        """Reject blank identifiers and timestamps used in place of business dates.

        :returns: None.
        :raises ValueError: The identifier or business date is invalid.
        """
        if (
            type(self.task_instance_id) is not str
            or not self.task_instance_id.strip()
            or type(self.as_of_date) is not date
        ):
            raise ValueError(
                f"Provide a nonblank task_instance_id and a business date. Received {self!r}."
            )


class DependencyRule(StrEnum):
    """Select how many child conditions must hold."""

    ALL = "ALL"
    ANY = "ANY"
    AT_LEAST_N = "AT_LEAST_N"
    EXACTLY_N = "EXACTLY_N"


@dataclass(frozen=True)
class TaskDependency:
    """Require a particular upstream result or accept success and skips by default.

    :param target: Upstream logical key.
    :param required: Exact terminal state or the default success rule.
    """

    target: InstanceKey
    required: TaskState | None = None  # By default, a skipped task also satisfies the dependency.

    def __post_init__(self) -> None:
        """Check the terminal state requested for this upstream task.

        :returns: None.
        :raises ValueError: The required state can still change during execution.
        """
        if self.required is not None and self.required not in TERMINAL_STATES:
            raise ValueError(
                f"Choose a terminal state for {self.target}. The requested state is {self.required!r}."
            )


@dataclass(frozen=True)
class DependencyGroup:
    """Combine nested conditions with a single counting rule.

    :param rule: Condition used to combine the children.
    :param children: Ordered child conditions.
    :param n: Threshold for a counting rule.
    """

    rule: DependencyRule
    children: tuple[TaskDependency | DependencyGroup, ...]
    n: int | None = None

    def __post_init__(self) -> None:
        """Freeze the candidates and check the threshold against their count.

        :returns: None.
        :raises ValueError: The rule, candidate count or threshold is invalid.
        """
        object.__setattr__(self, "children", tuple(self.children))
        if not self.children or type(self.rule) is not DependencyRule:
            raise ValueError(
                f"Choose a dependency rule and at least one candidate. "
                f"Received rule={self.rule!r}, candidates={len(self.children)}."
            )
        if self.rule in (DependencyRule.ALL, DependencyRule.ANY):
            if self.n is not None:
                raise ValueError(
                    f"Remove n={self.n!r} from {self.rule}. This rule takes no threshold."
                )
        elif type(self.n) is not int or not 0 <= self.n <= len(self.children):
            raise ValueError(
                f"For {self.rule}, choose an integer from 0 to {len(self.children)}. Received n={self.n!r}."
            )


@dataclass(frozen=True)
class TaskSpec:
    """Hold the resolved schedule, command and retry policy for one task.

    :param key: Business instance to register.
    :param depends: Dependency tree, if any.
    :param not_before: First permitted start instant.
    :param deadline: Last permitted start instant.
    :param priority: Dispatch precedence, highest first.
    :param tags: Worker labels required by this task.
    :param retries: Automatic retries allowed per run.
    :param retry_delay: Minimum wait before a retry.
    :param timeout: Maximum duration from actual start.
    :param argv: Resolved command and arguments.
    :param expected_exit_codes: Accepted integer codes. An empty list or None accepts any normal exit.
    :param task_id: Local name retained for tracing, independent of the logical key.
    :param cwd: Optional working directory for the worker.
    :param env: Sorted environment overrides for the worker.
    :param skip_when: Skip this version's first execution even if it would start paused.
    :param initial_state: Seed the first execution as Initialized or Paused.
    """

    key: InstanceKey
    depends: TaskDependency | DependencyGroup | None = None
    not_before: datetime | None = None
    deadline: datetime | None = None
    priority: int = 3000
    tags: frozenset[str] = frozenset()
    retries: int = 0
    retry_delay: timedelta = timedelta()
    timeout: timedelta | None = None
    argv: tuple[str, ...] = ()
    expected_exit_codes: list[int] | tuple[int, ...] | None = None
    initial_state: TaskState = TaskState.INITIALIZED
    task_id: str = field(default="", compare=False)
    cwd: str | None = None
    env: tuple[tuple[str, str], ...] = ()
    skip_when: bool = False

    def __post_init__(self) -> None:
        """Freeze mutable inputs and normalize both inclusive time bounds to UTC.

        Omitted and empty policies accept any normal exit. Store a sorted
        tuple so order and duplicates cannot cause conflicting seeds.

        :returns: None.
        :raises ValueError: A timestamp lacks an offset, the window is reversed,
            the priority is invalid, the retry policy is negative, the timeout is nonpositive or the
            exit policy or initial state is invalid.
        """
        if type(self.priority) is not int or not 0 <= self.priority <= 9999:
            raise ValueError(
                f"Set an integer priority from 0 to 9999 for {self.key}. Received {self.priority!r}."
            )
        if type(self.skip_when) is not bool:
            raise ValueError(
                f"Set skip_when to True or False for {self.key}. Received {self.skip_when!r}."
            )
        if self.initial_state not in (TaskState.INITIALIZED, TaskState.PAUSED):
            raise ValueError(
                f"Cannot seed {self.key}. Choose Initialized or Paused for initial_state. "
                f"Received {self.initial_state!r}."
            )
        object.__setattr__(self, "initial_state", TaskState(self.initial_state))
        object.__setattr__(self, "tags", frozenset(self.tags))
        object.__setattr__(self, "argv", tuple(self.argv))
        object.__setattr__(self, "env", tuple(sorted(self.env)))
        codes = self.expected_exit_codes
        if codes is not None:
            if type(codes) not in (list, tuple) or any(type(code) is not int for code in codes):
                raise ValueError(
                    f"Cannot schedule {self.key}. Set expected_exit_codes to a list of "
                    f"integers or None. Received {codes!r}."
                )
            object.__setattr__(self, "expected_exit_codes", tuple(sorted(set(codes))) or None)
        for name in ("not_before", "deadline"):
            if (value := getattr(self, name)) is not None:
                object.__setattr__(self, name, normalize_instant(value, f"{name} on {self.key}"))
        if self.not_before and self.deadline and self.deadline < self.not_before:
            raise ValueError(
                f"Cannot schedule {self.key}. Deadline {self.deadline} precedes the earliest start {self.not_before}."
            )
        if self.retries < 0 or self.retry_delay < timedelta():
            raise ValueError(
                f"Use a nonnegative retry count and delay for {self.key}. "
                f"Received retries={self.retries}, retry_delay={self.retry_delay}."
            )
        if self.timeout is not None and self.timeout <= timedelta():
            raise ValueError(f"Set a positive timeout for {self.key}. Received {self.timeout}.")
