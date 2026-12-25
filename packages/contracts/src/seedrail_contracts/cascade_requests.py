"""Separate operator selections from the immutable replayable recovery decision."""

from dataclasses import dataclass
from datetime import date, datetime

from pydantic import AwareDatetime, Field

from .management_messages import RequestKey
from .rpc_messages import WireRecord
from .task_definitions import InstanceKey, TaskState


class RecoveryChoice(WireRecord):
    """Identify one selected execution and its requested scheduling changes."""

    id: int = Field(gt=0, strict=True)
    paused: bool
    extend: bool


class CascadeRequest(WireRecord):
    """Select registered roots, an exploration horizon and optional confirmation."""

    key: InstanceKey
    start: date | None = None
    end: date | None = None
    until: date | None = None
    token: str = ""
    request_id: RequestKey | None = None
    items: tuple[RecoveryChoice, ...] = ()
    minutes: int | None = Field(default=None, gt=0, strict=True)
    target: AwareDatetime | None = None


class RecoveryEnvelope(WireRecord):
    """Attach only the grants verified by Management for this principal."""

    principal: RequestKey
    folders: tuple[str, ...]
    confirm: bool
    request: CascadeRequest


@dataclass(frozen=True)
class RecoveryItem:
    """Freeze one current attempt and the effective cutoff chosen for it.

    :param execution_id: Globally unique identity within this journal.
    :param state: Effective state accepted at confirmation.
    :param paused: Hold the execution until explicit release.
    :param deadline: Extended latest start or no change.
    """

    execution_id: int
    state: TaskState
    paused: bool
    deadline: datetime | None


@dataclass(frozen=True)
class CascadeBatch:
    """Journal a fully validated selection before stopping any command.

    :param principal: Authenticated operator.
    :param request_id: Idempotency key scoped to the operator.
    :param fingerprint: Stable signature of the confirmed input.
    :param items: Selected attempts in deterministic order.
    """

    principal: str
    request_id: str
    fingerprint: str
    items: tuple[RecoveryItem, ...]
