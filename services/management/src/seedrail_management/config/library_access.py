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
    """Check access at the registered folder or the requested creation site.

    :param db: Management database.
    :param user: Verified author.
    :param action: Requested mutation or read.
    :param item: Submitted selection.
    :returns: None.
    :raises ProtocolError: The user lacks access or the location is missing.
    """
    if action == "create_folder":
        user.require_access(EDIT, folder_path(db, item.parent_id or ""))
    elif action in ("rename_folder", "delete_folder"):
        user.require_access(EDIT, folder_path(db, item.folder_id or ""))
    else:
        path = template_path(db, item.template, item.folder_id or "")
        user.require_access(VIEW if action in ("read", "preview", "check") else EDIT, path)
