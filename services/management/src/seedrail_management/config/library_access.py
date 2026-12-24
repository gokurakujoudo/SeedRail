"""Apply the same folder grants to catalog browsing, writes and review decisions."""

import sqlite3
from typing import Any

from ..identity.folder_access import APPROVE, EDIT, VIEW, DeskIdentity, folder_path, template_path
from .config_models import ConfigRequest


def filter_catalog(
    db: sqlite3.Connection, user: DeskIdentity, data: dict[str, Any]
) -> dict[str, Any]:
    """Filter versions, reviews and directory ancestors before returning counts.

    :param db: Consistent library connection.
    :param user: Verified browser or API identity.
    :param data: Raw catalog snapshot.
    :returns: Visible nodes and concrete permitted actions.
    """
    visible: set[str] = set()
    capabilities: dict[str, list[str]] = {}
    for folder in ["", *(r["folder_id"] for r in data["folders"])]:
        path = folder_path(db, folder)
        if user.allows_access(VIEW, path):
            visible.update(path)
            capabilities[folder] = [
                right for right in (VIEW, EDIT, APPROVE) if user.allows_access(right, path)
            ]
    data["folders"] = [f for f in data["folders"] if f["folder_id"] in visible]
    data["files"] = [f for f in data["files"] if f["folder_id"] in capabilities]
    names = data["templates"] = [f["template"] for f in data["files"]]
    for kind in ("versions", "reviews"):
        data[kind] = [v for v in data[kind] if v["template"] in names]
    return dict(data, capabilities=capabilities)


def check_target(
    db: sqlite3.Connection, user: DeskIdentity, action: str, item: ConfigRequest
) -> None:
    """Bind a change to its real source and destination under the write lock.

    :param db: Management database.
    :param user: Verified author.
    :param action: Requested mutation or read.
    :param item: Submitted selection.
    :returns: None.
    :raises ProtocolError: The user lacks access or the location is missing.
    """
    if action == "create_folder":
        user.require_access(EDIT, folder_path(db, item.parent_id or ""))
    elif action in ("update_folder", "delete_folder"):
        origin = folder_path(db, item.folder_id or "")
        if (
            action == "update_folder"
            and item.parent_id is not None
            and len(origin) > 1
            and item.parent_id != origin[-2]
        ):
            user.require_access(APPROVE, origin[:-1])
            user.require_access(APPROVE, folder_path(db, item.parent_id))
        else:
            user.require_access(EDIT, origin)
    else:
        path = template_path(db, item.template, item.folder_id or "")
        if action == "move_file":
            user.require_access(APPROVE, path)
            user.require_access(APPROVE, folder_path(db, item.folder_id or ""))
        elif action in ("read", "preview", "check"):
            user.require_access(VIEW, path)
        else:
            user.require_access(EDIT, path)
