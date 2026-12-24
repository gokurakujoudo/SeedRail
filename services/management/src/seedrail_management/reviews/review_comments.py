"""Record range annotations against immutable proposal text."""

import json
import sqlite3

from seedrail_contracts.rpc_transport import ProtocolError

from .review_checks import load_pair
from .review_inputs import ReviewInput
from .review_schema import append_event


def record_comment(db: sqlite3.Connection, actor: str, action: str, item: ReviewInput) -> None:
    """Preserve the original position and append corrections to the same note.

    :param db: Write transaction holding the current round.
    :param actor: Authenticated participant.
    :param action: New note or correction.
    :param item: Selected range or original note and last observed correction.
    :returns: None.
    :raises ProtocolError: Empty message, invalid lines, foreign note or stale edit.
    """
    if not item.message.strip():
        raise ProtocolError("comment_required", 422)
    key = (item.pr, item.revision)
    if action == "edit_comment":
        row = db.execute(
            """SELECT actor,data FROM review_events
        WHERE pr=? AND revision=? AND id=? AND action='comment'""",
            (*key, item.comment_id),
        ).fetchone()
        if not row:
            raise ProtocolError("unknown_comment", 404)
        if row["actor"] != actor:
            raise ProtocolError("comment_owner_required", 403)
        last = db.execute(
            """SELECT COALESCE(MAX(id),0) FROM review_events
        WHERE pr=? AND revision=? AND action='edit_comment' AND json_extract(data,'$.comment_id')=?""",
            (*key, item.comment_id),
        ).fetchone()[0]
        if last != item.previous_edit:
            raise ProtocolError("comment_changed")
        data = json.loads(row["data"])
        data.update(comment_id=item.comment_id, message=item.message)
        append_event(db, *key, actor, action, **data)
        return
    end = item.end_line or item.line
    context = ""
    if item.side or item.line or end:
        if not item.side or not item.line or end < item.line:
            raise ProtocolError("invalid_position", 422)
        lines = (
            load_pair(db, *key)[item.side]
            .replace("\r\n", "\n")
            .replace("\r", "\n")
            .removesuffix("\n")
            .split("\n")
        )
        if end > len(lines):
            raise ProtocolError("invalid_position", 422)
        context = "\n".join(lines[item.line - 1 : end])
    append_event(
        db,
        *key,
        actor,
        action,
        side=item.side,
        line=item.line,
        end_line=end,
        context=context,
        message=item.message,
    )
