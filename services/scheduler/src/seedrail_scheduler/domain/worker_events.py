"""Validate worker capacity and feedback for a single execution."""

from dataclasses import dataclass
from datetime import datetime

from seedrail_contracts.task_definitions import normalize_instant
from seedrail_contracts.worker_dispatch import ExecutionReport


@dataclass(frozen=True)
class WorkerSnapshot:
    """Advertise routing tags, available service and total worker capacity.

    :param name: Worker identity.
    :param capacity: Total concurrent slots, including occupied slots.
    :param tags: Routing labels supported by the worker.
    :param managed: Require real completion and stop confirmation.
    :param online: Whether the worker may receive new work.
    """

    name: str
    capacity: int
    tags: frozenset[str] = frozenset()
    online: bool = True
    managed: bool = False

    def __post_init__(self) -> None:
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
    """Confirm receipt without claiming that a process has started.

    :param execution_id: Dispatched attempt acknowledged by the worker.
    """

    execution_id: int


@dataclass(frozen=True)
class ExecutionStarted:
    """Report a process start, optionally with the actual start time.

    :param execution_id: Dispatched attempt whose process started.
    :param actual_start: Worker start time, defaulting to report delivery.
    """

    execution_id: int
    actual_start: datetime | None = None

    def __post_init__(self) -> None:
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
    """Confirm that the command never started before its deadline.

    :param execution_id: Attempt confirmed not to have started.
    """

    execution_id: int


@dataclass(frozen=True)
class ExecutionFinished:
    """Report a process exit code or an execution error.

    :param execution_id: Attempt that returned a result.
    :param exit_code: Integer process status for a normal exit.
    :param error: Execution error when no process status is available.
    """

    execution_id: int
    exit_code: int | None = None
    error: str | None = None

    def __post_init__(self) -> None:
        """Check that the worker supplied exactly one kind of result.

        :returns: None.
        :raises ValueError: The worker supplied both result fields, neither
            field or an exit code that is not an integer.
        """
        if (self.exit_code is None) == (self.error is None):
            raise ValueError(
                f"Report either an exit code or an error for execution {self.execution_id}. "
                f"Received exit_code={self.exit_code!r}, error={self.error!r}."
            )
        if self.exit_code is not None and type(self.exit_code) is not int:
            raise ValueError(
                f"Execution {self.execution_id} requires an integer exit code. "
                f"Received {self.exit_code!r}."
            )


@dataclass(frozen=True)
class ExecutionSuperseded:
    """Confirm that a new task version has stopped the old execution.

    :param execution_id: Old attempt that can no longer start or run.
    """

    execution_id: int


@dataclass(frozen=True)
class MaintenanceControl:
    """Change the dispatch policy without suspending the scheduler clock.

    :param paused: Block new bindings while keeping existing orders valid.
    :param frame: Journal revision where this control takes effect.
    :param at: Scheduler time used to require fresh Worker inventories.
    """

    paused: bool = False
    frame: int = 0
    at: datetime | None = None


@dataclass(frozen=True)
class WorkerUpdate:
    """Apply a verified report or a durable withdrawal of an unaccepted binding.

    :param execution_id: Original attempt ID.
    :param worker: Worker that owns this binding.
    :param dispatch_seq: Binding number under reconciliation.
    :param report: Cumulative evidence, or None for confirmed withdrawal.
    """

    execution_id: int
    worker: str
    dispatch_seq: int
    report: ExecutionReport | None
