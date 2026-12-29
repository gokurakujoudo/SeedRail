"""Resolve saved review evidence by proposal, round and scenario identity."""

import json
import sqlite3
from typing import Any

from seedrail_contracts.rpc_transport import ProtocolError

from ..identity.folder_access import VIEW, DeskIdentity, folder_path
from .release_effects import ReleaseQuery
from .review_details import read_review


def check_release_access(db: sqlite3.Connection, user: DeskIdentity, pr: int) -> None:
    """Follow any folder move since the proposal was submitted.

    :param db: Live Management library.
    :param user: Current authenticated viewer.
    :param pr: Proposal number.
    :returns: None.
    :raises ProtocolError: The proposal is missing or its current folder is inaccessible.
    """
    review = read_review(db, pr)
    user.require_access(VIEW, folder_path(db, review["folder_id"]))


def read_scenario(
    db: sqlite3.Connection, user: DeskIdentity, query: ReleaseQuery
) -> dict[str, Any]:
    """Read one frozen pair, including older rounds after a resubmission.

    :param db: Management journal and this process's temporary trial table.
    :param user: Configuration viewer whose private trials may be selected.
    :param query: Immutable scenario reference. Caller assumptions never select a definition.
    :returns: One saved pair of reports for internal use only.
    :raises ProtocolError: The review or scenario is unavailable to this viewer.
    """
    check_release_access(db, user, query.pr)
    reference = (query.pr, query.revision, query.scenario_id)
    row = db.execute(
        """SELECT sample.value FROM review_checks AS c, json_each(c.results) AS sample
        WHERE c.pr=? AND c.revision=? AND 'formal:'||c.attempt||':'||sample.key=?
        UNION ALL
        SELECT result FROM review_trials WHERE pr=? AND revision=? AND trial=? AND shared=1
        UNION ALL
        SELECT result FROM scratch_trials WHERE pr=? AND revision=? AND trial=? AND actor=?""",
        (*reference, *reference, *reference, user.principal),
    ).fetchone()
    if row is None:
        raise ProtocolError("unknown_trial", 404)
    return json.loads(row[0])
