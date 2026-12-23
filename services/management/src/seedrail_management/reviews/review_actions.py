"""Validate actor-specific actions on a frozen proposal."""

import hashlib
import json
import sqlite3
from typing import Any

from seedrail_contracts.rpc_transport import ProtocolError

from ..config.template_store import TemplateStore
from ..identity.access_store import DeskIdentity
from .folder_policy import read_principal, save_policy
from .review_checks import load_pair, queue_attempt
from .review_details import check_round, count_votes
from .review_inputs import ReviewInput
from .review_rounds import merge_review, submit_review
from .review_schema import append_event

RIGHTS = {
    "submit_review": "config_edit",
    "close_review": "config_edit",
    "approve": "config_approve",
    "withdraw": "config_approve",
    "request_changes": "config_approve",
    "merge_review": "config_merge",
    "set_policy": "config_policy",
}


def share_trial(db: sqlite3.Connection, actor: str, item: ReviewInput) -> None:
    """Publish a server-generated result at most once on its original round.

    :param db: Management transaction.
    :param actor: Simulation owner.
    :param item: Opaque result ID and selected round.
    :returns: None.
    :raises ProtocolError: The result belongs to another user or comparison.
    """
    row = db.execute(
        "SELECT * FROM review_trials WHERE trial=? AND pr=? AND revision=? AND actor=?",
        (item.trial, item.pr, item.revision, actor),
    ).fetchone()
    if not row:
        raise ProtocolError("unknown_trial", 404)
    if not row["shared"]:
        db.execute("UPDATE review_trials SET shared=1 WHERE trial=?", (item.trial,))
        append_event(
            db,
            item.pr,
            item.revision,
            actor,
            "share_trial",
            trial=item.trial,
            result=json.loads(row["result"]),
            simulated=row["created"],
        )


def record_action(
    library: TemplateStore, user: DeskIdentity, action: str, item: ReviewInput
) -> dict[str, Any]:
    """Apply the authorized change using live proposal and folder data.

    :param library: Library locked by the calling transaction.
    :param user: Verified principal.
    :param action: Registered mutation.
    :param item: Parsed proposal details.
    :returns: Non-sensitive acknowledgement.
    :raises ProtocolError: Ownership, line position, trial or gate check failed.
    """
    db, actor = library.db, user.principal
    if action == "set_policy":
        return save_policy(library.store, actor, item)
    if action == "submit_review":
        return submit_review(library, actor, item)
    review = check_round(db, item)
    ref = dict(pr=item.pr, revision=item.revision)
    if action == "merge_review":
        return merge_review(db, actor, item, review)
    if action == "close_review":
        if review["owner"] != actor:
            raise ProtocolError("branch_owner_required", 403)
        db.execute("UPDATE config_reviews SET state='closed' WHERE pr=?", (item.pr,))
    elif action == "share_trial":
        share_trial(db, actor, item)
        return ref
    elif action == "comment":
        if not item.message.strip():
            raise ProtocolError("comment_required", 422)
        context = ""
        if item.side or item.line:
            if not item.side or not item.line:
                raise ProtocolError("invalid_position", 422)
            lines = load_pair(db, item.pr, item.revision)[item.side].splitlines()
            if item.line > len(lines):
                raise ProtocolError("invalid_position", 422)
            context = lines[item.line - 1]
        append_event(
            db,
            item.pr,
            item.revision,
            actor,
            action,
            side=item.side,
            line=item.line,
            context=context,
            message=item.message,
        )
        return ref
    else:
        if review["pending_update"] or review["base"] != review["head"]:
            raise ProtocolError("review_changed")
        if action == "retry_checks":
            if review["checks"] != "failed":
                raise ProtocolError("checks_not_failed")
            queue_attempt(db, item.pr, item.revision)
        else:
            if actor == review["owner"]:
                raise ProtocolError("author_vote", 403)
            if action == "approve" and review["checks"] not in ("passed", "partial"):
                raise ProtocolError("checks_required")
            if (
                item.trial
                and not db.execute(
                    """SELECT 1 FROM review_trials WHERE pr=? AND revision=?
                AND trial=? AND shared=1""",
                    (item.pr, item.revision, item.trial),
                ).fetchone()
            ):
                raise ProtocolError("unknown_trial", 404)
    append_event(
        db,
        item.pr,
        item.revision,
        actor,
        action,
        message=item.message,
        trial=item.trial,
        policy=count_votes(db, review)["policy"],
    )
    return ref


def apply_review(
    library: TemplateStore, user: DeskIdentity, action: str, item: ReviewInput
) -> dict[str, Any]:
    """Bind one idempotency key to the full authenticated mutation.

    :param library: Local version library.
    :param user: Principal verified at the HTTP boundary.
    :param action: Allowlisted write route.
    :param item: Request including its retry key.
    :returns: Original or newly committed result.
    :raises ProtocolError: Grants, request identity or business rules failed.
    :raises sqlite3.Error: Receipt, audit and business state roll back together.
    """
    if not item.request_id:
        raise ProtocolError("request_id_required", 422)
    db, owner = library.db, user.principal
    fingerprint = hashlib.sha256((action + item.model_dump_json()).encode()).hexdigest()
    with db:
        db.execute("BEGIN IMMEDIATE")
        if read_principal(db, owner) != user:
            raise ProtocolError("grants_changed", 403)
        if action in RIGHTS:
            user.require_access(RIGHTS[action])
        elif not any(
            user.allows_access(r) for r in ("config_edit", "config_approve", "config_merge")
        ):
            raise ProtocolError("permission_denied", 403)
        receipt = library.read_receipt(owner, item.request_id, fingerprint)
        if receipt:
            return receipt
        result = record_action(library, user, action, item)
        db.execute(
            "INSERT INTO template_receipts VALUES(?,?,?,?)",
            (owner, item.request_id, fingerprint, json.dumps(result)),
        )
        library.store.write_event(
            owner,
            "config_" + action,
            "saved",
            item.request_id,
            context=json.dumps(dict(template=item.template, folder_id=item.folder_id, **result)),
        )
        return result
