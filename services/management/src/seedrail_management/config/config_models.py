"""Declare private host settings and public configuration input fields."""

from datetime import date
from pathlib import Path

from pydantic import Field
from seedrail_contracts.management_messages import RequestKey
from seedrail_contracts.rpc_messages import ServiceAddress, WireRecord


class GitSettings(WireRecord):
    """Select an independent repository on the Management host.

    :param executable: Local Git binary.
    :param config_repo: Absolute business repository root.
    """

    executable: Path = Path()
    config_repo: Path = Path()


class ManagementSettings(WireRecord):
    """Describe the local monitor and its private connection.

    :param git: Optional configuration editor connection.
    :param port: Loopback listening port.
    :param idle_seconds: Inactivity limit for a browser session.
    :param lifetime_seconds: Maximum time after login.
    :param database: Private Management database.
    :param scheduler: Local Scheduler and dedicated service credential.
    """

    git: GitSettings | None = None
    port: int = Field(gt=0, le=65535)
    idle_seconds: int = Field(default=1800, gt=0)
    lifetime_seconds: int = Field(default=43200, gt=0)
    database: Path
    scheduler: ServiceAddress


class ConfigRequest(WireRecord):
    """Accept only relative files, fixed identifiers and literal simulation inputs."""

    repo: str = ""
    base: str = ""
    commit: str = ""
    draft: str = ""
    revision: int = -1
    files: dict[str, str] | None = None
    path: str = ""
    day: date | None = None
    parameters: dict[str, str | bool | int | float] = Field(default_factory=dict)
    message: str = Field(default="", max_length=300)
    request_id: RequestKey | None = None
    proof: str = ""
