"""Define immutable task inputs and logical business identities."""

from collections.abc import Mapping
from dataclasses import dataclass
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


@dataclass(frozen=True, order=True, init=False)
class InstanceKey:
    """Identify a task by group, task, business date and business dimensions."""

    task_group_id: str
    task_id: str
    as_of_date: date
    locator: tuple[tuple[str, str], ...]

    def __init__(
        self,
        task_group_id: str,
        task_id: str,
        as_of_date: date,
        locator: Mapping[str, str] | None = None,
    ):
        """Identify one task across registration batches and execution attempts.

        :param task_group_id: Stable group identifier.
        :param task_id: Task identifier within the group.
        :param as_of_date: Business date, independent of the scheduler clock.
        :param locator: Business dimensions copied in sorted key order.
        :returns: None.
        :raises ValueError: An identifier is empty or the business date is invalid.
        """
        if not task_group_id or not task_id or type(as_of_date) is not date:
            raise ValueError(
                f"Provide a group ID, a task ID and a business date. "
                f"Received group={task_group_id!r}, task={task_id!r}, as_of_date={as_of_date!r}."
            )
        object.__setattr__(self, "task_group_id", task_group_id)
        object.__setattr__(self, "task_id", task_id)
        object.__setattr__(self, "as_of_date", as_of_date)
        object.__setattr__(self, "locator", tuple(sorted((locator or {}).items())))


class DependencyRule(StrEnum):
    """Select how many child conditions must hold."""

    ALL = "ALL"
    ANY = "ANY"
    AT_LEAST_N = "AT_LEAST_N"
    EXACTLY_N = "EXACTLY_N"


@dataclass(frozen=True)
class TaskDependency:
    """Require a particular upstream result or accept success and skips by default."""

    target: InstanceKey
    required: TaskState | None = None  # By default, a skipped task also satisfies the dependency.

    def __post_init__(self):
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
    """Combine nested conditions with a single counting rule."""

    rule: DependencyRule
    children: tuple[TaskDependency | DependencyGroup, ...]
    n: int | None = None

    def __post_init__(self):
        """Freeze the candidates and check the threshold against their count.

        :returns: None.
        :raises ValueError: The rule, candidate count or threshold is invalid.
        """
        object.__setattr__(self, "children", tuple(self.children))
        if not self.children or not isinstance(self.rule, DependencyRule):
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
    """Hold the resolved schedule, command and retry policy for one task."""

    key: InstanceKey
    depends: TaskDependency | DependencyGroup | None = None
    not_before: datetime | None = None
    deadline: datetime | None = None
    priority: int = 0
    tags: frozenset[str] = frozenset()
    retries: int = 0
    retry_delay: timedelta = timedelta()
    timeout: timedelta | None = None
    argv: tuple[str, ...] = ()

    def __post_init__(self):
        """Freeze mutable inputs and normalize both inclusive time bounds to UTC.

        :returns: None.
        :raises ValueError: A timestamp lacks an offset, the window is reversed,
            the retry policy is negative or the timeout is nonpositive.
        """
        object.__setattr__(self, "tags", frozenset(self.tags))
        object.__setattr__(self, "argv", tuple(self.argv))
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
