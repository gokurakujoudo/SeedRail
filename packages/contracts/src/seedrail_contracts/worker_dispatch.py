"""Describe one immutable command and the facts a Worker can confirm."""

from datetime import datetime, timedelta
from typing import Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from .task_definitions import InstanceKey

type StopReason = Literal["cancel", "supersede", "interrupt"]
type FinishReason = Literal[
    "exit", "cancel", "supersede", "interrupt", "expired", "timeout", "launch", "logs", "lost"
]


class DispatchRequest(BaseModel):
    """Bind a single execution to its frozen task version.

    :param dispatch_seq: Monotonic binding number within one execution.
    :param source: Stable identity of the Scheduler database.
    :param execution_id: Attempt ID within that database.
    :param key: Logical task and business date.
    :param version: Zero-based task revision.
    :param attempt: Execution number for display.
    :param worker: Intended destination.
    :param argv: Executable and literal arguments.
    :param env: Environment overrides.
    :param cwd: Business working directory.
    :param deadline: Last permitted start instant.
    :param manual: Whether an operator bypassed the start window.
    :param timeout: Maximum elapsed time for the entire tree.
    """

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid", hide_input_in_errors=True)
    dispatch_seq: int = Field(default=1, gt=0)
    source: str = Field(min_length=1)
    execution_id: int = Field(gt=0)
    key: InstanceKey
    version: int = Field(ge=0)
    attempt: int = Field(gt=0)
    worker: str = Field(min_length=1)
    argv: tuple[str, ...] = Field(min_length=1, repr=False)
    env: tuple[tuple[str, str], ...] = Field(default=(), repr=False)
    cwd: str | None = None
    deadline: AwareDatetime | None = None
    manual: bool = False
    timeout: timedelta | None = Field(default=None, gt=timedelta())

    @model_validator(mode="after")
    def validate_command(self) -> Self:
        """Reject ambiguous executable names and malformed environment entries.

        :returns: This validated request.
        :raises ValueError: Windows would reinterpret or truncate the command.
        """
        names = {name.upper() for name, _ in self.env}
        if (
            not self.source.strip()
            or not self.worker.strip()
            or not self.argv[0].strip()
            or self.argv[0].rstrip(" .").lower().endswith((".bat", ".cmd"))
            or any("\0" in part for part in (*self.argv, self.cwd or ""))
            or len(names) != len(self.env)
            or any(not name or "=" in name or "\0" in name + value for name, value in self.env)
        ):
            raise ValueError(
                f"Check the executable, destination and environment for execution {self.execution_id}. Use a native executable and unique variable names."
            )
        return self


class ExecutionReport(BaseModel):
    """Capture evidence for the Scheduler without choosing the instance result.

    :param source: Originating database.
    :param execution_id: Execution within the source.
    :param revision: Monotonic evidence revision, scoped to a ticket.
    :param ticket: Unique local log and process identifier.
    :param accepted_at: Time of durable reservation.
    :param started_at: Actual business start.
    :param pid: Business process ID for diagnostics only.
    :param main_exit_at: Time the main exit was observed.
    :param exit_code: Natural main return value, if observed.
    :param finished_at: Confirmed end of the tree.
    :param elapsed: Monotonic seconds used by the business tree.
    :param reason: Final fact, absent while outstanding.
    :param detail: Diagnostic suitable for the operator.
    """

    model_config = ConfigDict(frozen=True)
    source: str
    execution_id: int
    revision: int = Field(default=1, ge=1)
    ticket: str
    accepted_at: datetime
    started_at: datetime | None = None
    pid: int | None = None
    main_exit_at: datetime | None = None
    exit_code: int | None = None
    finished_at: datetime | None = None
    elapsed: float | None = None
    reason: FinishReason | None = None
    detail: str = ""


class WorkerHealth(BaseModel):
    """Describe availability independently of process connectivity.

    :param worker: Name advertised for dispatch.
    :param generation: Session identifier.
    :param sequence: Ordered observation within the session.
    :param observed_at: UTC sample time.
    :param capacity: Configured slots.
    :param occupied: Reservations including unconfirmed stops.
    :param available: Slots offered to the Scheduler.
    :param reason: Why admission is suspended.
    :param blocked_at: Time admission closed.
    """

    model_config = ConfigDict(frozen=True)
    worker: str
    generation: str
    sequence: int
    observed_at: datetime
    capacity: int
    occupied: int
    available: int
    reason: str
    blocked_at: datetime | None
