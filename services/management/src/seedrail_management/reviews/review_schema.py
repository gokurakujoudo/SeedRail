"""Keep frozen evidence independent of editable branch lifetimes."""

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any

from seedrail_contracts.rpc_transport import ProtocolError

from ..config.config_models import ConfigRequest


def current_time() -> str:
    """Timestamp an audit entry in UTC.

    :returns: ISO timestamp.
    """
    return datetime.now(UTC).isoformat()


def install_reviews(db: sqlite3.Connection) -> None:
    """Install review storage and a read-only projection of current branch freshness.

    :param db: Management database with the template library.
    :returns: None.
    :raises sqlite3.Error: Database initialization failed.
    """
    db.executescript("""
    CREATE TABLE IF NOT EXISTS review_policies(
      folder_id TEXT PRIMARY KEY, minimum INTEGER, blocking INTEGER, stamp TEXT NOT NULL);
    INSERT OR IGNORE INTO review_policies VALUES('',1,1,'root');
    CREATE TABLE IF NOT EXISTS config_reviews(
      pr INTEGER PRIMARY KEY, template TEXT, version TEXT, branch TEXT, owner TEXT,title TEXT,reason TEXT,
      revision INTEGER DEFAULT 0, state TEXT DEFAULT 'open', merged TEXT, created TEXT);
    CREATE UNIQUE INDEX IF NOT EXISTS open_branch ON config_reviews(version) WHERE state='open';
    CREATE TABLE IF NOT EXISTS review_rounds(
      pr INTEGER,revision INTEGER, base TEXT,stamp TEXT,source TEXT,samples TEXT,cause TEXT,created TEXT,activate INTEGER NOT NULL,
      PRIMARY KEY(pr,revision));
    CREATE TABLE IF NOT EXISTS review_checks(
      attempt INTEGER PRIMARY KEY,pr INTEGER,revision INTEGER,started TEXT,finished TEXT,checker TEXT,
      status TEXT DEFAULT 'pending',results TEXT DEFAULT '[]');
    CREATE INDEX IF NOT EXISTS pending_checks ON review_checks(attempt) WHERE status='pending';
    CREATE INDEX IF NOT EXISTS checks_by_round ON review_checks(pr,revision,attempt);
    CREATE TABLE IF NOT EXISTS review_events(
      id INTEGER PRIMARY KEY,pr INTEGER,revision INTEGER,actor TEXT, action TEXT,created TEXT, data TEXT);
    CREATE INDEX IF NOT EXISTS events_by_round ON review_events(pr,revision,id);
    CREATE TABLE IF NOT EXISTS review_trials(
      trial TEXT PRIMARY KEY,pr INTEGER,revision INTEGER,actor TEXT,created TEXT,result TEXT,shared INTEGER DEFAULT 0);
    CREATE VIEW IF NOT EXISTS review_overview AS
      SELECT p.*,r.activate, g.folder_id,g.head,r.base,r.stamp, b.official,
        d.stamp AS draft_stamp, (p.state='open' AND d.stamp IS NOT r.stamp) AS pending_update,
        (SELECT status FROM review_checks c WHERE c.pr=p.pr AND c.revision=p.revision
          ORDER BY attempt DESC LIMIT 1) AS checks
      FROM config_reviews p JOIN template_groups g USING(template)
      JOIN review_rounds r USING(pr,revision) JOIN template_versions b ON b.version=r.base
      LEFT JOIN template_versions d ON d.version=p.version;
    """)


def append_event(
    db: sqlite3.Connection, pr: int, revision: int, actor: str, action: str, **data: Any
) -> None:
    """Preserve the original decision and its context.

    :param db: Caller transaction.
    :param pr: Review number.
    :param revision: Immutable round number.
    :param actor: Principal making the change.
    :param action: Timeline event.
    :param data: Event-specific fields.
    :returns: None.
    :raises sqlite3.Error: The transaction could not record the event.
    """
    db.execute(
        "INSERT INTO review_events(pr,revision,actor,action,created,data) VALUES(?,?,?,?,?,?)",
        (pr, revision, actor, action, current_time(), json.dumps(data)),
    )


def confirm_deletion(db: sqlite3.Connection, owner: str, item: ConfigRequest) -> None:
    """Close only the exact review confirmed in the delete dialog.

    :param db: Branch deletion transaction.
    :param owner: Verified branch owner.
    :param item: Expected review identity or zero for no open review.
    :returns: None.
    :raises ProtocolError: The branch acquired, lost or advanced its review.
    """
    row = db.execute(
        "SELECT pr,revision FROM config_reviews WHERE version=? AND state='open'", (item.version,)
    ).fetchone()
    if tuple(row or (0, 0)) != (item.pr, item.revision):
        raise ProtocolError("confirm_review_close")
    if row:
        db.execute("UPDATE config_reviews SET state='closed' WHERE pr=?", (item.pr,))
        append_event(db, item.pr, item.revision, owner, "delete_branch")
