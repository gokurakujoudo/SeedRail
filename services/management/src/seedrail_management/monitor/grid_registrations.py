"""Group effective Scheduler receipts under the matching Management requests."""

import json
import sqlite3
from collections import defaultdict
from hashlib import sha256
from operator import itemgetter
from typing import Any

from ..identity.folder_access import DeskIdentity


def derive_reference(source: str, identifier: str) -> str:
    """Build a stable display reference without returning the submission key.

    :param source: Scheduler identity separating journals after a reset.
    :param identifier: Private parent request or daily submission ID.
    :returns: A display-only reference shared by pending and activated views.
    """
    return sha256(json.dumps([source, identifier]).encode()).hexdigest()[:24]


def attach_unchanged_days(
    db: sqlite3.Connection,
    user: DeskIdentity,
    result: dict[str, Any],
    group: str,
    batches: dict[str, dict[str, Any]],
    dates: set[str],
) -> None:
    """Include retained dates of an observed batch without marking any task.

    Management never submits a fully retained day to the Scheduler. Its
    receipt is useful only when another day identifies this parent batch.

    :param db: Management journal holding the original selections.
    :param user: Current principal, authorized independently for each day.
    :param result: Visible cells and runtime identity.
    :param group: Exact group on the current grid.
    :param batches: Confirmed or pending batches from this page.
    :param dates: All registered business dates on this page, including live cells.
    :returns: None. Adds retained days to matching batches.
    :raises sqlite3.Error: The historical choices are unreadable.
    """
    ids = [k.removeprefix("history.") for k, v in batches.items() if v["kind"] == "history"]
    if not ids:
        return
    for key, raw in db.execute(
        """SELECT id, info FROM seed_runs
        WHERE status='unchanged' AND json_extract(info,'$.runtime_source')=?
        AND json_extract(info,'$.group')=?
        AND json_extract(info,'$.batch') IN (SELECT value FROM json_each(?))""",
        (result["source"], group, json.dumps(ids)),
    ):
        info = json.loads(raw)
        if info["day"] in dates and user.allows_access("read_formal", tuple(info["scope"])):
            batches["history." + info["batch"]]["days"].append(
                dict(
                    day=info["day"],
                    submission="desk." + key,
                    official=info["official"],
                    waiting=False,
                    kept=True,
                    changes=[],
                )
            )


def attach_registrations(
    db: sqlite3.Connection, user: DeskIdentity, result: dict[str, Any], group: str
) -> None:
    """Describe actual registration changes on this group page.

    A waiting request has no affected cells yet. For a completed request the
    Scheduler receipt prevails over a delayed Management acknowledgment. A
    local file uses its own submission ID and has no Management request.

    :param db: Current Management journal.
    :param user: Current folder grants.
    :param result: Authorized Scheduler observation with private receipt facts.
    :param group: Exact group requested by the browser, empty on dynamic grids.
    :returns: None. Consumes private fields and attaches public batches in place.
    :raises sqlite3.Error: The seed request journal could not be read.
    """
    facts = result.pop("_registrations", None)
    result.update(batches=[], batches_incomplete=False)
    if not facts or not user.allows_access("read_formal"):
        return
    daily: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for change in facts["changes"]:
        daily[change["submission"]].append(change)
    ids = set(daily).union(facts["waiting"])
    matches = {
        key: json.loads(info)
        for key, info in db.execute(
            """SELECT id, info FROM seed_runs
            WHERE id IN (SELECT value FROM json_each(?)) AND status != 'rejected'
            AND json_extract(info,'$.runtime_source')=? AND json_extract(info,'$.group')=?""",
            (json.dumps([s[5:] for s in ids if s.startswith("desk.")]), result["source"], group),
        )
    }
    batches: dict[str, dict[str, Any]] = {}
    incomplete = facts["incomplete"]
    for submission in sorted(ids):
        waiting = submission in facts["waiting"]
        changes = daily[submission]
        day = facts["waiting"][submission] if waiting else changes[0]["day"]
        key = "offline." + submission
        kind = "offline"
        created = "" if waiting else changes[0]["activated"]
        official = None
        if submission.startswith("desk."):
            info = matches.get(submission[5:])
            if (
                not info
                or info["day"] != day
                or not user.allows_access("read_formal", tuple(info["scope"]))
            ):
                incomplete = True
                continue
            created = info["created"]
            official = info["official"]
            if info.get("batch"):
                key, kind = "history." + info["batch"], "history"
            else:
                key = submission
                kind = "automatic" if info["parent_execution"] else "manual"
        batch = batches.setdefault(key, dict(id=key, kind=kind, created=created, days=[]))
        batch["created"] = min(batch["created"], created)
        batch["days"].append(
            dict(
                day=day,
                submission=submission,
                waiting=waiting,
                official=official,
                changes=[{k: c[k] for k in ("task", "version", "restricted")} for c in changes],
            )
        )
    dates = set(facts.get("dates", ())) or {item["key"]["as_of_date"] for item in result["items"]}
    attach_unchanged_days(db, user, result, group, batches, dates)
    for batch in batches.values():
        batch["id"] = derive_reference(result["source"], batch["id"])
        batch["days"].sort(key=itemgetter("day"))
        for receipt in batch["days"]:
            receipt["submission"] = derive_reference(result["source"], receipt["submission"])
    result.update(
        batches=sorted(batches.values(), key=lambda b: (b["created"], b["id"]), reverse=True),
        batches_incomplete=incomplete,
    )
