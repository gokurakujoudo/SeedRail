"""Project review readiness from current grants and the exact submitted round."""

import json
import sqlite3
from typing import Any

from seedrail_contracts.rpc_transport import ProtocolError

from ..identity.folder_access import APPROVE, folder_path
from .folder_policy import read_principal, resolve_policy
from .review_inputs import ReviewInput


def read_review(db: sqlite3.Connection, pr: int) -> dict[str, Any]:
    """Resolve a review by immutable proposal number.

    :param db: Template library.
    :param pr: Proposal number.
    :returns: Live metadata, without source text.
    :raises ProtocolError: The proposal does not exist.
    """
    row = db.execute("SELECT * FROM review_overview WHERE pr=?", (pr,)).fetchone()
    if not row:
        raise ProtocolError("unknown_review", 404)
    return dict(row)


def check_round(db: sqlite3.Connection, item: ReviewInput) -> dict[str, Any]:
    """Reject delayed actions directed to a replaced or closed round.

    :param db: Management transaction.
    :param item: Proposal number, group and expected revision.
    :returns: Current metadata.
    :raises ProtocolError: Refresh required before acting.
    """
    review = read_review(db, item.pr)
    if (review["template"], review["revision"], review["state"]) != (
        item.template,
        item.revision,
        "open",
    ):
        raise ProtocolError("review_changed")
    return review


def has_skips(db: sqlite3.Connection, review: dict[str, Any]) -> bool:
    """Check the last formal attempt for exceptions requiring a reviewer note.

    :param db: Management transaction.
    :param review: Pinned proposal and round.
    :returns: Whether any of the formal checks was skipped.
    :raises sqlite3.Error: The attempt could not be read.
    """
    return bool(
        db.execute(
            """SELECT 1 FROM json_each((SELECT results FROM review_checks
        WHERE pr=? AND revision=? ORDER BY attempt DESC LIMIT 1)) AS r
        WHERE json_extract(r.value,'$.after.skipped')=1""",
            (review["pr"], review["revision"]),
        ).fetchone()
    )


def count_votes(db: sqlite3.Connection, review: dict[str, Any]) -> dict[str, Any]:
    """Recalculate the gate using the latest decision per enabled non-author.

    :param db: Read snapshot or merge transaction.
    :param review: Current proposal metadata.
    :returns: Policy, counted names and all reasons preventing merge.
    """
    policy = resolve_policy(db, review["folder_id"])
    decisions = dict(
        db.execute(
            """SELECT actor,action FROM review_events WHERE pr=? AND revision=?
        AND action IN ('approve','withdraw','request_changes') ORDER BY id""",
            (review["pr"], review["revision"]),
        )
    )
    blockers: list[str] = []
    approvals: list[str] = []
    requests: list[str] = []
    if review["state"] != "open":
        blockers.append(review["state"])
    elif review["pending_update"] or review["head"] != review["base"]:
        blockers.append("pending_update")
    else:
        for actor, action in decisions.items():
            identity = read_principal(db, actor)
            if (
                identity
                and identity.allows_access(APPROVE, folder_path(db, review["folder_id"]))
                and action != "withdraw"
            ):
                (approvals if action == "approve" else requests).append(actor)
        if review["checks"] not in ("passed", "partial", "skipped"):
            blockers.append(review["checks"])
        if requests and policy["blocking"]:
            blockers.append("changes_requested")
        if len(approvals) < policy["minimum"]:
            blockers.append("needs_votes")
    return dict(policy=policy, approvals=approvals, requests=requests, blockers=blockers)


def describe_review(db: sqlite3.Connection, pr: int) -> dict[str, Any]:
    """Return historical comparisons and original discussion positions.

    :param db: Read snapshot of the library.
    :param pr: Requested review.
    :returns: Current readiness and all past rounds with evidence.
    :raises ProtocolError: Unknown proposal number.
    """
    review = read_review(db, pr)
    rounds: list[dict[str, Any]] = []
    for row in db.execute(
        """SELECT r.*,v.source AS before,v.official FROM review_rounds r JOIN
            template_versions v ON v.version=r.base WHERE r.pr=? ORDER BY revision""",
        (pr,),
    ):
        key = (pr, row["revision"])
        checks = [
            dict(c, results=json.loads(c["results"]))
            for c in db.execute(
                "SELECT * FROM review_checks WHERE pr=? AND revision=? ORDER BY attempt", key
            )
        ]
        events = [
            dict(e, data=json.loads(e["data"]))
            for e in db.execute(
                "SELECT * FROM review_events WHERE pr=? AND revision=? ORDER BY id", key
            )
        ]
        rounds.append(dict(row, events=events, checks=checks, samples=json.loads(row["samples"])))
    latest = db.execute(
        "SELECT official,source FROM template_versions WHERE version=?", (review["head"],)
    ).fetchone()
    return dict(
        review,
        rounds=rounds,
        reference=dict(pr=pr, revision=review["revision"]),
        latest=dict(latest),
        **count_votes(db, review),
    )
