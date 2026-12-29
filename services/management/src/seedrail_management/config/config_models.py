"""Declare private host settings and public configuration input fields."""

from datetime import date
from pathlib import Path

from pydantic import Field
from seedrail_contracts.management_messages import RequestKey
from seedrail_contracts.rpc_messages import ServiceAddress, WireRecord

from .access_notes import AccessNote


class ManagementSettings(WireRecord):
    """Describe the local monitor and its private connection.

    :param port: Loopback listening port.
    :param idle_seconds: Inactivity limit for a browser session.
    :param lifetime_seconds: Maximum time after login.
    :param database: Private Management database.
    :param scheduler: Local Scheduler and dedicated service credential.
    :param access_notes: Approved, read-only input labels for specific task deployments.
    """

    port: int = Field(gt=0, le=65535)
    idle_seconds: int = Field(default=1800, gt=0)
    lifetime_seconds: int = Field(default=43200, gt=0)
    database: Path
    scheduler: ServiceAddress
    access_notes: tuple[AccessNote, ...] = Field(default=(), repr=False)


class ConfigRequest(WireRecord):
    """Select one group, an optional snapshot and a named branch.

    :param filename: Original import basename when no explicit template ID is given.
    :param template: Stable task_group_template_id.
    :param branch: User-chosen branch name for creation.
    :param version: Opaque snapshot identifier scoped to the template.
    :param stamp: Last observed content token for conflict detection.
    :param source: Complete single-file text when saving.
    :param official: Reserved for the server. Clients cannot assign main version numbers.
    :param note: Optional description of this change.
    :param day: Business date for simulation.
    :param parameters: Literal, non-sensitive business inputs.
    :param request_id: Idempotency key for mutations.
    :param folder_id: Selected folder or file destination. An empty string selects the root.
    :param parent_id: Parent for a new folder. Existing folders keep their original parent.
    :param pr: Expected open review when deleting a draft.
    :param revision: Confirmed review round to close with the draft.
    :param name: Display name for a shared folder.
    """

    filename: str = Field(default="", max_length=255)
    template: str = Field(default="", max_length=128)
    branch: str = Field(default="", max_length=100)
    version: str = ""
    stamp: str = ""
    source: str | None = None
    official: int | None = Field(default=None, strict=True, gt=0, le=2147483647)
    note: str = Field(default="", max_length=300)
    day: date | None = None
    parameters: dict[str, str | bool | int | float] = Field(default_factory=dict)
    request_id: RequestKey | None = None
    folder_id: str | None = Field(default=None, max_length=32)
    parent_id: str | None = Field(default=None, max_length=32)
    name: str = Field(default="", max_length=100)
    pr: int = 0
    revision: int = 0


class PreviewRequest(ConfigRequest):
    """Accept exact typed expressions only on the isolated editor preview route.

    :param expressions: LCL values evaluated with the selected business date. The
        interpreter rejects duplicate bindings and mismatched declared types.
    """

    expressions: dict[str, str] = Field(default_factory=dict[str, str])
