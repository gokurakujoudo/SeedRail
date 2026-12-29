"""Freeze active template versions for one managed expression evaluation."""

import sqlite3
from typing import Any

from seedrail_contracts.rpc_transport import ProtocolError


def read_calendars(db: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """Read active immutable sources and publication revisions in a single statement.

    :param db: Management configuration database.
    :returns: Private interpreter input keyed by template name.
    :raises sqlite3.Error: The template library could not be read.
    """
    return {
        r["template"]: dict(r) if r["version"] else {}
        for r in db.execute("""
        SELECT g.template, v.source, v.official, v.version, COALESCE(r.sequence,0) AS sequence
        FROM template_groups g LEFT JOIN seed_publications p ON g.template=p.template
        LEFT JOIN template_versions v ON p.version=v.version
        LEFT JOIN publication_revision r ON r.template=p.template ORDER BY g.template
    """)
    }


def verify_calendars(db: sqlite3.Connection, reports: list[dict[str, Any]]) -> None:
    """Reject stale calendar reads even when two versions happen to agree on a date.

    :param db: Current Management configuration database.
    :param reports: Daily simulations and the exact sources actually read.
    :returns: None.
    :raises ProtocolError: A used activation changed during evaluation.
    :raises sqlite3.Error: The template library could not be read.
    """
    for report in reports:
        for entry in report.get("calendar_sources", []):
            if not db.execute(
                """SELECT 1 FROM seed_publications p LEFT JOIN publication_revision r
                ON p.template=r.template WHERE p.template=? AND p.version=?
                AND COALESCE(r.sequence,0)=?""",
                (entry["template"], entry["version"], entry["sequence"]),
            ).fetchone():
                raise ProtocolError("main_changed")
