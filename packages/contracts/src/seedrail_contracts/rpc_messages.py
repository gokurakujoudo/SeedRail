"""Define the same-version loopback protocol shared by the three services."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel, model_validator

from .seed_batches import SeedBatch
from .worker_dispatch import DispatchRequest, ExecutionReport, StopReason, WorkerHealth


class SeedDocument(RootModel[SeedBatch]):
    """Encode a Seed as an unwrapped JSON document."""


class WireRecord(BaseModel):
    """Reject unrecognized fields on local service messages."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class ServiceAddress(WireRecord):
    """Describe a configured loopback peer.

    :param port: Local TCP port.
    :param token: Private credential for this service relationship.
    """

    port: int = Field(gt=0, le=65535)
    token: str = Field(min_length=16, repr=False)


class SchedulerSettings(ServiceAddress):
    """Configure a single Scheduler writer.

    :param management_token: Optional separate credential for Management.
    :param maintenance_token: Optional credential for local dispatch maintenance.
    :param database: SQLite file.
    :param workers: Allowed identities and fixed endpoints.
    :param silence: Maximum heartbeat silence in seconds.
    """

    management_token: str | None = Field(default=None, min_length=16, repr=False)
    maintenance_token: str | None = Field(default=None, min_length=16, repr=False)
    database: Path
    workers: dict[str, ServiceAddress]
    silence: float = Field(default=15, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def check_credentials(self) -> SchedulerSettings:
        """Keep Management operations isolated from publisher and Worker grants.

        :returns: Validated local settings.
        :raises ValueError: Management or maintenance shares another role's credential.
        """
        services = {self.token, *(worker.token for worker in self.workers.values())}
        if self.management_token in services:
            raise ValueError("Use a separate token for Management on this Scheduler.")
        if self.maintenance_token and self.maintenance_token in {*services, self.management_token}:
            raise ValueError("Use a separate token for Scheduler maintenance.")
        return self


class WorkerSettings(ServiceAddress):
    """Configure an independently started Worker.

    :param name: Registered routing identity.
    :param root: Private journal directory.
    :param logs: Optional separate log volume.
    :param scheduler_port: Destination for heartbeats and reports.
    :param capacity: Total concurrent slots.
    :param tags: Worker capabilities.
    :param interval: Heartbeat period in seconds.
    """

    name: str = Field(min_length=1)
    root: Path
    logs: Path | None = None
    scheduler_port: int = Field(gt=0, le=65535)
    capacity: int = Field(gt=0)
    tags: frozenset[str] = frozenset()
    interval: float = Field(default=5, gt=0, allow_inf_nan=False)


class WorkerPulse(WireRecord):
    """Register or refresh a Worker generation.

    :param protocol: Wire version.
    :param release: Software release.
    :param scheduler_port: Target loaded by the Worker. Absent on earlier observations.
    :param store_id: Durable journal identity.
    :param boot: Persisted startup counter.
    :param session: Scheduler lease, blank only on registration.
    :param health: Local admission and capacity observation.
    :param tags: Available routing labels.
    :param active: Source, execution and binding currently reserved.
    :param pending: Unacknowledged terminal or progress records.
    :param unconfirmed: All pending bindings, including records beyond the first report page.
    """

    protocol: Literal[1] = 1
    release: Literal["0.0.15"] = "0.0.15"
    scheduler_port: int | None = Field(default=None, gt=0, le=65535, strict=True)
    store_id: str
    boot: int
    session: str = ""
    health: WorkerHealth
    tags: frozenset[str]
    active: tuple[tuple[str, int, int], ...]
    pending: int
    unconfirmed: tuple[tuple[str, int, int], ...] = ()


class WorkerSession(WireRecord):
    """Bind traffic to a particular pair of running services.

    :param source: Stable Scheduler database identity.
    :param session: Fresh session identity.
    :param generation: Worker process generation.
    """

    source: str
    session: str
    generation: str


class BoundCommand(WireRecord):
    """Describe one versioned launch or stop request.

    :param lease: Session allowed to send this instruction.
    :param order: Frozen command for the specific assignment.
    :param stop: Optional reason to stop.
    """

    lease: WorkerSession
    order: DispatchRequest
    stop: StopReason | None = None


class DeliveryRecord(WireRecord):
    """Return a cumulative observation or durable withdrawal.

    :param order: Exact dispatch to which the evidence belongs.
    :param report: Latest observation, if any.
    :param withdrawn: Positive proof that this binding cannot start.
    """

    order: DispatchRequest
    report: ExecutionReport | None = None
    withdrawn: bool = False


class ReportBatch(WireRecord):
    """Submit unconfirmed observations after registration or reconnection.

    :param lease: Current transport session.
    :param worker: Sender name.
    :param records: Ordered observations, including prior process generations.
    """

    lease: WorkerSession
    worker: str
    records: tuple[DeliveryRecord, ...]


class LogSlice(WireRecord):
    """Resume a single output stream by byte position.

    :param data: Base64-encoded raw bytes.
    :param next_offset: First unread byte.
    :param ended: Whether the command has finished and all available bytes were read.
    :param complete: Whether storage retained a complete stream.
    """

    data: str
    next_offset: int
    ended: bool
    complete: bool
