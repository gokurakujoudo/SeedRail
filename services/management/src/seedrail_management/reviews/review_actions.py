"""Validate actor-specific actions on a frozen proposal."""

import hashlib
import json
import sqlite3
from typing import Any

from seedrail_contracts.rpc_transport import ProtocolError

from ..config.template_store import TemplateStore
from ..identity.access_store import DeskIdentity
from ..identity.folder_access import APPROVE, EDIT, folder_path, template_path
from .folder_policy import read_principal, save_policy
from .review_checks import queue_attempt
from .review_comments import record_comment
from .review_details import check_round, count_votes, has_skips
from .review_inputs import ReviewInput
from .review_rounds import merge_review, submit_review
from .review_schema import append_event

RIGHTS = {
    "submit_review": EDIT,
    "close_review": EDIT,
    "approve": APPROVE,
    "withdraw": APPROVE,
    "request_changes": APPROVE,
    "merge_review": APPROVE,
    "set_policy": APPROVE,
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
        """SELECT * FROM (
        SELECT * FROM scratch_trials UNION ALL SELECT * FROM review_trials WHERE shared=1
        ) WHERE trial=? AND pr=? AND revision=? AND actor=?""",
        (item.trial, item.pr, item.revision, actor),
    ).fetchone()
    if not row:
        raise ProtocolError("unknown_trial", 404)
    if not row["shared"]:
        db.execute(
            """INSERT INTO review_trials SELECT trial,pr,revision,actor,created,result,1
          FROM scratch_trials WHERE trial=?""",
            (item.trial,),
        )
        db.execute("DELETE FROM scratch_trials WHERE trial=?", (item.trial,))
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
    elif action in ("comment", "edit_comment"):
        record_comment(db, actor, action, item)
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
            if action == "withdraw" and item.trial:
                raise ProtocolError("unexpected_trial", 422)
            if action == "approve" and review["checks"] not in ("passed", "partial", "skipped"):
                raise ProtocolError("checks_required")
            if action == "approve" and has_skips(db, review) and not item.message.strip():
                raise ProtocolError("approval_note_required", 422)
            if (
                item.trial
                and not db.execute(
                    """SELECT 1 FROM review_trials WHERE pr=? AND revision=?
                AND trial=? AND shared=1 UNION ALL
                SELECT 1 FROM review_checks AS c,json_each(c.results) AS sample
                WHERE c.pr=? AND c.revision=? AND 'formal:'||c.attempt||':'||sample.key=?""",
                    (item.pr, item.revision, item.trial) * 2,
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
        path = (
            folder_path(db, item.folder_id)
            if action == "set_policy"
            else template_path(db, item.template)
        )
        if action == "merge_review" and not user.allows_access(APPROVE, path):
            user.require_access(EDIT, path)
            if (
                db.execute(
                    "SELECT 1 FROM config_reviews WHERE pr=? AND owner=? AND template=?",
                    (item.pr, owner, item.template),
                ).fetchone()
                is None
            ):
                raise ProtocolError("permission_denied", 403)
        elif action in RIGHTS:
            user.require_access(RIGHTS[action], path)
        elif not (user.allows_access(EDIT, path) or user.allows_access(APPROVE, path)):
            raise ProtocolError("permission_denied", 403)
        if action == "merge_review" and "activate" in item.model_fields_set:
            raise ProtocolError("activation_frozen", 422)
        if action == "submit_review" and "activate" not in item.model_fields_set:
            raise ProtocolError("activation_required", 422)
        receipt = library.read_receipt(owner, item.request_id, fingerprint)
        if receipt:
            return receipt
        result = record_action(library, user, action, item)
        db.execute(
            "INSERT INTO template_receipts VALUES(?,?,?,?)",
            (owner, item.request_id, fingerprint, json.dumps(result)),
        )
        library.bind_receipt(owner, item.request_id, path)
        library.store.write_event(
            owner,
            "config_" + action,
            "saved",
            item.request_id,
            context=json.dumps(dict(template=item.template, folder_id=item.folder_id, **result)),
        )
        return result
