"""Resolve approval rules by folder identity at the moment of each action."""

import json
import sqlite3
from typing import Any
from uuid import uuid4

from seedrail_contracts.rpc_transport import ProtocolError

from ..config.config_models import ConfigRequest
from ..identity.access_store import AccessStore, DeskIdentity
from .review_inputs import ReviewInput


def read_principal(db: sqlite3.Connection, name: str) -> DeskIdentity | None:
    """Read current grants inside the transaction, including API-only users.

    :param db: Management database.
    :param name: Stable account identity.
    :returns: Enabled identity or None when disabled or missing.
    """
    row = db.execute(
        """SELECT rights FROM principals LEFT JOIN accounts USING(name)
    WHERE name=? AND COALESCE(enabled,1)=1""",
        (name,),
    ).fetchone()
    return DeskIdentity.model_validate_json(row[0]) if row else None


def resolve_policy(db: sqlite3.Connection, folder: str) -> dict[str, Any]:
    """Resolve each field independently and record its full source path.

    :param db: Template library.
    :param folder: Existing folder ID or the built-in root.
    :returns: Local values, effective values, paths and write stamp.
    :raises ProtocolError: The selected folder no longer exists.
    """
    rows = db.execute(
        """WITH RECURSIVE path(id,label,parent,depth) AS (
    SELECT folder_id,name,parent_id,1 FROM template_folders WHERE folder_id=?
    UNION ALL SELECT f.folder_id,f.name,f.parent_id,p.depth+1 FROM template_folders f JOIN path p ON f.folder_id=p.parent
    ), tree AS (SELECT * FROM path UNION ALL SELECT '','Task Group Root',NULL,0)
    SELECT id,label,minimum,blocking,stamp FROM tree LEFT JOIN review_policies ON folder_id=id
    ORDER BY (id='') DESC, depth DESC""",
        (folder,),
    ).fetchall()
    if rows[-1]["id"] != folder:
        raise ProtocolError("unknown_folder", 404)
    path: list[str] = []
    result: dict[str, Any] = {}
    for row in rows:
        path.append(row["label"])
        for field in ("minimum", "blocking"):
            if row[field] is not None:
                result[field] = row[field] if field == "minimum" else bool(row[field])
                result[field + "_from"] = " / ".join(path)
    local = rows[-1]
    return dict(
        result,
        path=" / ".join(path),
        folder_id=folder,
        stamp=local["stamp"] or "",
        local_minimum=local["minimum"],
        local_blocking=None if local["blocking"] is None else bool(local["blocking"]),
    )


def list_impact(db: sqlite3.Connection, folder: str) -> list[dict[str, Any]]:
    """List templates and open reviews within a policy or move scope.

    :param db: Management database.
    :param folder: Selected subtree.
    :returns: One entry per affected file with its effective policy and open reviews.
    """
    rows = db.execute(
        """WITH RECURSIVE subtree(id) AS (SELECT ? UNION ALL
      SELECT folder_id FROM template_folders JOIN subtree ON parent_id=id)
      SELECT template,folder_id FROM template_groups JOIN subtree ON folder_id=id ORDER BY template""",
        (folder,),
    )
    return [
        dict(
            template=name,
            policy=resolve_policy(db, location),
            reviews=[
                r[0]
                for r in db.execute(
                    "SELECT pr FROM config_reviews WHERE template=? AND state='open'", (name,)
                )
            ],
        )
        for name, location in rows
    ]


def guard_move(
    store: AccessStore, owner: str, action: str, item: ConfigRequest
) -> dict[str, Any] | None:
    """Require policy authority for every actual move, even between identical policies.

    :param store: Locked template library.
    :param owner: Authenticated editor.
    :param action: File move or directory update.
    :param item: Current identity and proposed destination.
    :returns: Prior rules on a move. The folder store handles missing identities.
    :raises ProtocolError: Missing policy permission or unknown destination.
    """
    db = store.db
    if action == "move_file":
        row = db.execute(
            "SELECT folder_id FROM template_groups WHERE template=?", (item.template,)
        ).fetchone()
        destination = item.folder_id
    else:
        row = db.execute(
            "SELECT parent_id FROM template_folders WHERE folder_id=?", (item.folder_id,)
        ).fetchone()
        destination = item.parent_id
    if row and destination is not None and row[0] != destination:
        principal = read_principal(db, owner)
        if not principal or not principal.allows_access("task_group_config_approval"):
            raise ProtocolError("permission_denied", 403)
        return capture_scope(db, action, item)
    return None


def capture_scope(db: sqlite3.Connection, action: str, item: ConfigRequest) -> dict[str, Any]:
    """Record effective rules at the actual file or each affected subtree location.

    :param db: Locked library before or after the move.
    :param action: File or folder relocation.
    :param item: Stable file or folder identifier.
    :returns: Rule paths and open proposal numbers for the audit trail.
    :raises ProtocolError: A referenced folder has disappeared.
    """
    if action == "move_file":
        folder = db.execute(
            "SELECT folder_id FROM template_groups WHERE template=?", (item.template,)
        ).fetchone()[0]
        return dict(template=item.template, policy=resolve_policy(db, folder))
    folder = item.folder_id or ""
    return dict(folder=folder, policy=resolve_policy(db, folder), impact=list_impact(db, folder))


def save_policy(store: AccessStore, owner: str, item: ReviewInput) -> dict[str, Any]:
    """Replace explicit overrides and audit the change in the receipt transaction.

    :param store: Current identity and audit store.
    :param owner: Authorized policy administrator.
    :param item: Folder, expected stamp and two local settings.
    :returns: Replacement policy stamp.
    :raises ProtocolError: Stale stamp or missing root defaults.
    """
    db = store.db
    old = resolve_policy(db, item.folder_id)
    if old["stamp"] != item.stamp:
        raise ProtocolError("policy_changed")
    if not item.folder_id and None in (item.minimum, item.blocking):
        raise ProtocolError("root_policy_required", 422)
    stamp = uuid4().hex
    db.execute(
        "INSERT OR REPLACE INTO review_policies VALUES(?,?,?,?)",
        (item.folder_id, item.minimum, item.blocking, stamp),
    )
    store.write_event(
        owner,
        "config_policy",
        "changed",
        item.request_id,
        context=json.dumps(dict(before=old, after=resolve_policy(db, item.folder_id))),
    )
    return dict(stamp=stamp)
