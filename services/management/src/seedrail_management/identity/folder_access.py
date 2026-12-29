"""Resolve current grants against a live or frozen folder path."""

import sqlite3
from typing import Self

from pydantic import Field, model_validator
from seedrail_contracts.management_messages import AccessRight, RequestKey
from seedrail_contracts.rpc_messages import WireRecord
from seedrail_contracts.rpc_transport import ProtocolError

VIEW = "task_group_config_view"
EDIT = "task_group_config_edit"
APPROVE = "task_group_config_approval"
EXECUTE = "task_execute"
TEMPORARY = "one_off_task_execute"
ROOT = ("",)
IMPLIED_BY: dict[str, set[str]] = {
    VIEW: {EDIT, APPROVE, "audit"},
    "task_view": {EXECUTE, "audit"},
    "read_formal": {EXECUTE, "audit"},
    "read_temporary": {TEMPORARY, "audit"},
}


def folder_path(db: sqlite3.Connection, folder: str) -> tuple[str, ...]:
    """Read the complete root-to-leaf identity at registration.

    :param db: Management database.
    :param folder: Stable folder identifier.
    :returns: Ordered ancestors including the folder.
    :raises ProtocolError: The folder no longer exists.
    """
    ids: list[str] = []
    while folder:
        ids.append(folder)
        row = db.execute(
            "SELECT parent_id FROM template_folders WHERE folder_id=?", (folder,)
        ).fetchone()
        if not row:
            raise ProtocolError("unknown_folder", 404)
        folder = row[0]
    return (*ROOT, *reversed(ids))


def template_path(db: sqlite3.Connection, template: str, fallback: str = "") -> tuple[str, ...]:
    """Resolve a template from the library rather than the submitted path.

    :param db: Management database.
    :param template: Stable template ID.
    :param fallback: Destination of a new template.
    :returns: Trusted folder ancestry.
    :raises ProtocolError: The folder no longer exists.
    """
    row = db.execute(
        "SELECT folder_id FROM template_groups WHERE template=?", (template,)
    ).fetchone()
    return folder_path(db, row[0] if row else fallback)


class DeskIdentity(WireRecord):
    """Combine root grants with explicit descendants, keeping audit read-only."""

    principal: RequestKey
    rights: frozenset[AccessRight]
    folders: dict[str, frozenset[AccessRight]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_scope(self) -> Self:
        """Prevent promotion of the reserved operator and scoped audit grants.

        :returns: The validated identity.
        :raises ValueError: The built-in account or audit grant is misconfigured.
        """
        if self.principal == "admin" and (self.rights or self.folders):
            raise ValueError("The built-in admin account cannot hold business grants.")
        if any(not name or "audit" in grants for name, grants in self.folders.items()):
            raise ValueError(f"Use a folder ID and grant audit globally for {self.principal}.")
        return self

    def grant_sources(self, right: str) -> dict[str, set[str]]:
        """Find the direct grants that confer a particular capability.

        :param right: Operation to check, including formal and temporary reads.
        :returns: Each granting folder and all matching direct rights on it.
        """
        grants = {right} | IMPLIED_BY.get(right, set())
        return {
            key: matches
            for key, values in {**self.folders, "": self.rights}.items()
            if (matches := grants.intersection(values if not key else values - {"admin", "audit"}))
        }

    def allowed_folders(self, right: str) -> set[str]:
        """Find every root of a granted subtree.

        :param right: Requested operation.
        :returns: Matching folder IDs, including the empty root where applicable.
        """
        return set(self.grant_sources(right))

    def allows_access(self, right: str, path: tuple[str, ...] | None = None) -> bool:
        """Match a concrete folder or test whether navigation is available.

        :param right: Operation to check.
        :param path: Current or registration-time ancestry. None checks navigation only.
        :returns: Whether a matching grant exists.
        """
        allowed = self.allowed_folders(right)
        return bool(allowed if path is None else allowed.intersection(path))

    def require_access(self, right: str, path: tuple[str, ...] | None = None) -> None:
        """Reject an unauthorized operation before disclosing content.

        :param right: Operation to check.
        :param path: Stable ancestry for the target.
        :returns: None.
        :raises ProtocolError: The caller lacks this grant.
        """
        if not self.allows_access(right, path):
            raise ProtocolError("permission_denied", 403)
