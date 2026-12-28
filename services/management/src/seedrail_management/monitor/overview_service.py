"""Join scoped scheduler observations to local publication and continuation health."""

import sqlite3
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from seedrail_contracts.rpc_transport import ProtocolError

from ..config.config_rules import check_disabled
from ..identity.folder_access import DeskIdentity
from ..seeding.seed_registry import collect_series, read_publication


def list_folders(db: sqlite3.Connection, roots: set[str]) -> dict[str, str]:
    """Name only granted ancestors and descendants without disclosing sibling locations.

    :param db: Local identity and template directory.
    :param roots: Task and one-off monitoring grants.
    :returns: Permitted folder IDs with short paths relative to the first visible folder.
    :raises sqlite3.Error: Folder metadata is unavailable.
    """
    paths = {
        row[0]: (row[1], row[2])
        for row in db.execute("SELECT folder_id,parent_id,name FROM template_folders")
    }
    folders: dict[str, str] = {}
    for folder in paths:
        current = folder
        labels: list[str] = []
        while current and current not in roots:
            current, name = paths[current]
            labels.append(name)
        if current in roots:
            if current:
                labels.append(paths[current][1])
            folders[folder] = " / ".join(reversed(labels))
    return folders


def count_series(
    db: sqlite3.Connection,
    records: list[dict[str, Any]],
    allowed: set[str],
    folder: str,
    runtime_source: str,
) -> dict[str, int] | None:
    """Group by authorized scheduling identities, independent of the date filter.

    :param db: Local Seed history.
    :param records: Authorized Scheduler views of real continuations.
    :param allowed: Registered directories with formal execution detail access.
    :param folder: Optional selected ancestor.
    :param runtime_source: Runtime identifier that issued the current Scheduler snapshot.
    :returns: Current continuation counts or no history for view-only users.
    :raises sqlite3.Error: Publication or history lookup failed.
    """
    if not allowed:
        return None
    totals: Counter[str] = Counter()
    inactive: dict[str, bool] = {}
    for group in collect_series(db, records, allowed, runtime_source=runtime_source):
        run = group["link"] or next(
            (h for h in group["history"] if h["runtime_source"] == runtime_source), None
        )
        if not run or folder and folder not in run["scope"]:
            continue
        template = group["template"]
        if template not in inactive:
            row = read_publication(db, template)
            inactive[template] = not row or check_disabled(row["source"])
        state = (
            "none" if not group["link"] else "disabled" if inactive[template] else group["status"]
        )
        totals[state] += 1
    return dict(totals)


def enrich_overview(db: sqlite3.Connection, user: DeskIdentity, data: dict[str, Any]) -> None:
    """Strip private join keys even when a separate configuration read fails.

    :param db: Management store.
    :param user: Current approved caller.
    :param data: Scheduler snapshot updated in place.
    :returns: None. A missing configuration observation is distinct from zero incidents.
    :raises ProtocolError: The supplied folder lies outside the user's visible tree.
    """
    records = data.pop("continuations")
    data.update(monitor_at=datetime.now(UTC), config_at=None, seeders=None, folders={})
    folder = data["folder"]
    try:
        folders = list_folders(
            db, user.allowed_folders("task_view") | user.allowed_folders("read_temporary")
        )
        if folder and folder not in folders:
            raise ProtocolError("permission_denied", 403)
        data["folders"] = folders
        data["seeders"] = count_series(
            db, records, user.allowed_folders("read_formal"), folder, data["source"]
        )
        data["config_at"] = datetime.now(UTC)
    except sqlite3.Error:
        if folder and not data["folders"]:
            raise ProtocolError("configuration_unavailable", 503) from None
