"""Resolve reviewed connection names without inspecting a Worker's environment."""

import sqlite3
from typing import Annotated, Any, Literal

from pydantic import Field, field_validator
from seedrail_contracts.rpc_messages import WireRecord
from seedrail_contracts.rpc_transport import ProtocolError

from ..identity.folder_access import VIEW, DeskIdentity, folder_path, template_path
from .config_rules import SECRET

type PublicLabel = Annotated[str, Field(pattern=r"^[\w-][\w .-]*$", max_length=72)]


class AccessNote(WireRecord):
    """Describe one deployment's expected input in an approved manual revision.

    :param template: Stable template ID.
    :param version: Immutable main version ID from the library.
    :param folder_id: Template folder at publication.
    :param task: Task name within this template.
    :param tags: Exact nonempty set of required Worker tags.
    :param alias: Public logical name of the feed or input.
    :param team: Responsible team.
    :param manual: Public ID of the approved manual.
    :param revision: Approved manual revision number.
    :param manual_folder: Directory controlling access to the manual.
    :param verify: Checklist to show. It cannot contain a custom command.
    """

    template: str = Field(min_length=1, max_length=128)
    version: str = Field(min_length=1)
    folder_id: str
    task: str = Field(min_length=1)
    tags: frozenset[str] = Field(min_length=1)
    alias: PublicLabel
    team: PublicLabel
    manual: PublicLabel
    revision: int = Field(strict=True, gt=0)
    manual_folder: str
    verify: Literal["feed", "mapping", "release"]

    @field_validator("alias", "team", "manual")
    @classmethod
    def validate_label(cls, value: str) -> str:
        """Apply the library's credential check to fields intended for display.

        :param value: Public deployment label.
        :returns: Label approved for display.
        :raises ValueError: The label resembles a credential.
        """
        if SECRET.search(value):
            raise ValueError("Use a public label without credential markers.")
        return value


def read_access_notes(
    db: sqlite3.Connection,
    user: DeskIdentity,
    notes: tuple[AccessNote, ...],
    row: sqlite3.Row,
    tasks: list[dict[str, Any]],
) -> list[dict[str, object]]:
    """Match one visible manual per task after final template authorization.

    :param db: Management library holding current folder IDs.
    :param user: Principal rechecked after the simulation.
    :param notes: Deployment's reviewed declarations.
    :param row: Pinned library snapshot.
    :param tasks: Evaluated task definitions for this exact day and parameter set.
    :returns: Approved labels only. Missing and restricted entries look identical.
    :raises ProtocolError: The template's own folder was removed.
    :raises sqlite3.Error: The directory tree is unavailable.
    """
    if not notes or row["official"] is None:
        return []
    path = template_path(db, row["template"])
    required = {task["task_id"]: frozenset(task["tags"]) for task in tasks}
    matches: dict[str, list[AccessNote]] = {}
    for note in notes:
        if (
            note.template != row["template"]
            or note.version != row["version"]
            or note.folder_id != path[-1]
            or note.tags != required.get(note.task)
        ):
            continue
        try:
            audience = folder_path(db, note.manual_folder)
        except ProtocolError:
            continue
        if user.allows_access(VIEW, audience):
            matches.setdefault(note.task, []).append(note)
    return [
        dict(
            task=note.task,
            tags=sorted(note.tags),
            alias=note.alias,
            team=note.team,
            manual=note.manual,
            revision=note.revision,
            verify=note.verify,
            official=row["official"],
        )
        for group in matches.values()
        if len(group) == 1
        for note in group
    ]
