"""Freeze proposals and advance a single template main in one transaction."""

import json
import sqlite3
from typing import Any
from uuid import uuid4

from seedrail_contracts.rpc_transport import ProtocolError

from ..config.config_models import ConfigRequest
from ..config.template_store import TemplateStore
from .review_checks import queue_attempt
from .review_details import check_round, count_votes
from .review_inputs import ReviewInput
from .review_schema import append_event, current_time


def start_round(
    db: sqlite3.Connection,
    pr: int,
    base: str,
    draft: sqlite3.Row,
    samples: str,
    cause: str,
    activate: bool,
) -> dict[str, int]:
    """Freeze one exact source, base and set of business inputs.

    :param db: Active write transaction.
    :param pr: Proposal receiving the round.
    :param base: Immutable main snapshot ID.
    :param draft: Source and observed content stamp.
    :param samples: Serialized formal inputs.
    :param activate: Publication decision submitted for approval.
    :param cause: Opening, submission or automatic main change.
    :returns: New review reference.
    :raises sqlite3.Error: Could not freeze the comparison or queue its checks.
    """
    revision = db.execute(
        "UPDATE config_reviews SET revision=revision+1 WHERE pr=? RETURNING revision", (pr,)
    ).fetchone()[0]
    db.execute(
        "INSERT INTO review_rounds VALUES(?,?,?,?,?,?,?,?,?)",
        (
            pr,
            revision,
            base,
            draft["stamp"],
            draft["source"],
            samples,
            cause,
            current_time(),
            activate,
        ),
    )
    queue_attempt(db, pr, revision)
    return dict(pr=pr, revision=revision)


def submit_review(library: TemplateStore, owner: str, item: ReviewInput) -> dict[str, int]:
    """Open a proposal or explicitly resubmit the same author's saved branch.

    :param library: Template store in the caller transaction.
    :param owner: Verified editor.
    :param item: Expected draft, main and optional open proposal.
    :returns: New round identity.
    :raises ProtocolError: Ownership, freshness or required fields failed.
    """
    db = library.db
    draft = library.read_version(
        ConfigRequest(template=item.template, version=item.version, stamp=item.stamp)
    )
    if not draft["branch"] or draft["owner"] != owner:
        raise ProtocolError("branch_owner_required", 403)
    head = db.execute(
        "SELECT head FROM template_groups WHERE template=?", (item.template,)
    ).fetchone()[0]
    if head != item.base or not item.stamp:
        raise ProtocolError("review_changed")
    if item.pr:
        review = check_round(db, item)
        if review["version"] != item.version:
            raise ProtocolError("review_changed")
        pr = item.pr
    else:
        if not item.title.strip() or not item.reason.strip():
            raise ProtocolError("review_description_required", 422)
        if db.execute(
            "SELECT 1 FROM config_reviews WHERE version=? AND state='open'", (item.version,)
        ).fetchone():
            raise ProtocolError("review_exists")
        pr = db.execute(
            """INSERT INTO config_reviews(template,version,branch,owner,title,reason,created)
            VALUES(?,?,?,?,?,?,?) RETURNING pr""",
            (
                item.template,
                item.version,
                draft["branch"],
                owner,
                item.title,
                item.reason,
                current_time(),
            ),
        ).fetchone()[0]
    return start_round(
        db,
        pr,
        head,
        draft,
        json.dumps(item.model_dump(mode="json")["samples"]),
        "resubmit" if item.pr else "open",
        item.activate,
    )


def merge_review(
    db: sqlite3.Connection, actor: str, item: ReviewInput, review: dict[str, Any]
) -> dict[str, Any]:
    """Replace main with the entire frozen text and refresh competing proposals.

    :param db: Immediate write transaction shared with audit and receipt storage.
    :param actor: Current holder of merge permission.
    :param item: Reviewed round and optional acceptance rationale.
    :param review: Open proposal reloaded under the write lock.
    :returns: New main snapshot and its official number.
    :raises ProtocolError: A gate failed or the source is no longer current.
    :raises sqlite3.Error: No partial result will be committed.
    """
    from ..seeding.seed_registry import select_main

    gate = count_votes(db, review)
    if gate["blockers"]:
        raise ProtocolError("merge_blocked")
    if review["checks"] == "partial" and not item.message.strip():
        raise ProtocolError("failure_reason_required", 422)
    version, official = uuid4().hex, review["official"] + 1
    db.execute(
        """INSERT INTO template_versions(version,template,official,owner,source,stamp,note,updated)
        SELECT ?,?,?,?,source,?,?,? FROM review_rounds WHERE pr=? AND revision=?""",
        (
            version,
            item.template,
            official,
            actor,
            uuid4().hex,
            f"#{item.pr} {review['title']}",
            current_time(),
            item.pr,
            item.revision,
        ),
    )
    db.execute(
        "UPDATE template_groups SET head=?,active=0 WHERE template=?", (version, item.template)
    )
    prior = db.execute(
        "SELECT version FROM seed_publications WHERE template=?", (item.template,)
    ).fetchone()
    previous = prior[0] if prior else None
    if review["activate"]:
        select_main(db, item.template, version, True)
    if (
        db.execute(
            "DELETE FROM template_versions WHERE version=? AND stamp=? AND template=? AND official IS NULL",
            (review["version"], review["stamp"], item.template),
        ).rowcount
        != 1
    ):
        raise ProtocolError("review_changed")
    db.execute("UPDATE config_reviews SET state='merged',merged=? WHERE pr=?", (version, item.pr))
    append_event(
        db,
        item.pr,
        item.revision,
        actor,
        "merge_review",
        **gate,
        previous_publication=previous,
        publication=version if review["activate"] else previous,
        activate=bool(review["activate"]),
        message=item.message,
        base=review["base"],
        version=version,
        official=official,
        request_id=item.request_id,
    )
    peers = db.execute(
        """SELECT o.pr,r.stamp,r.source,r.samples,r.activate FROM review_overview o
       JOIN review_rounds r USING(pr,revision) WHERE o.template=? AND o.state='open' AND NOT o.pending_update""",
        (item.template,),
    ).fetchall()
    for peer in peers:
        # A new base requires fresh consent for calendar exceptions from both parties.
        samples = json.loads(peer["samples"])
        for sample in samples:
            sample.pop("skip_reason", None)
        start_round(
            db, peer["pr"], version, peer, json.dumps(samples), "main_changed", peer["activate"]
        )
    return dict(pr=item.pr, revision=item.revision, version=version, official=official)
