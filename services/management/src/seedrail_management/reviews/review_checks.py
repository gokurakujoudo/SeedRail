"""Run paired simulations outside write transactions and recover unfinished checks."""

import asyncio
import json
import sqlite3
from typing import Any
from uuid import uuid4

from seedrail_contracts.rpc_transport import ProtocolError

from ..config.preview_runner import run_preview
from .review_schema import current_time

BLOCKING_ERRORS = {
    "dependency_cycle",
    "duplicate_instance_key",
    "sensitive_configuration",
    "seeder_unavailable",
    "preview_timeout",
    "preview_too_large",
    "preview_unavailable",
}


def compare_sample(pair: sqlite3.Row, sample: dict[str, Any]) -> dict[str, Any]:
    """Evaluate each side independently so a broken main can still be corrected.

    :param pair: Frozen template and two sources.
    :param sample: Day and explicit inputs, empty for a disabled group.
    :returns: Both outcomes without subprocess exception text.
    """
    result: dict[str, Any] = dict(sample=sample)
    for side in ("before", "after"):
        try:
            report = run_preview(
                template=pair["template"],
                source=pair[side],
                **{k: v for k, v in sample.items() if k != "title"},
            )
            if not sample and report["enabled"]:
                report = dict(error="date_required")
        except ProtocolError as exc:
            report = dict(error=exc.code)
        except OSError, ValueError:
            report = dict(error="preview_unavailable")
        result[side] = report
    return result


def classify_results(results: list[dict[str, Any]]) -> str:
    """Distinguish an explainable failed sample from a hard validation failure.

    :param results: At least one paired outcome.
    :returns: Candidate status. Main failures are informational.
    """
    errors = [r["after"]["error"] for r in results if "error" in r["after"]]
    if len(errors) == len(results) or BLOCKING_ERRORS.intersection(errors):
        return "failed"
    return "partial" if errors else "passed"


def queue_attempt(db: sqlite3.Connection, pr: int, revision: int) -> None:
    """Create a recoverable pending check in the round transaction.

    :param db: Review database.
    :param pr: Proposal number.
    :param revision: Submitted round.
    :returns: None.
    :raises sqlite3.Error: The attempt could not be queued.
    """
    db.execute(
        "INSERT INTO review_checks(pr,revision,started,checker) VALUES(?,?,?,'0.0.11')",
        (pr, revision, current_time()),
    )


def load_pair(db: sqlite3.Connection, pr: int, revision: int) -> sqlite3.Row:
    """Resolve sources only from immutable snapshots.

    :param db: Template library.
    :param pr: Submitted proposal.
    :param revision: Selected review round.
    :returns: Both sources and formal sample list.
    :raises sqlite3.Error: The library could not be read.
    """
    row: sqlite3.Row = db.execute(
        """SELECT p.template,v.source AS before,r.source AS after,r.samples
       FROM review_rounds r JOIN config_reviews p USING(pr) JOIN template_versions v ON v.version=r.base
       WHERE r.pr=? AND r.revision=?""",
        (pr, revision),
    ).fetchone()
    return row


class ReviewChecks:
    """Serialize formal checks while leaving the Management event loop available."""

    def __init__(self, db: sqlite3.Connection):
        """Attach a single consumer to the existing SQLite journal.

        :param db: Management database.
        :returns: None.
        """
        self.db = db
        self.lock = asyncio.Lock()
        db.executescript("""
        PRAGMA temp_store=MEMORY;
        CREATE TEMP TABLE scratch_trials AS SELECT * FROM main.review_trials WHERE 0;
        """)

    async def finish_checks(self) -> None:
        """Resume committed attempts, including those interrupted by a restart.

        :returns: None. Late results remain attached to their original attempts.
        :raises sqlite3.Error: The attempt remains pending on a failed write.
        """
        async with self.lock:
            rows = self.db.execute(
                "SELECT * FROM review_checks WHERE status='pending' ORDER BY attempt"
            ).fetchall()
            for row in rows:
                pair = load_pair(self.db, row["pr"], row["revision"])
                inputs: list[dict[str, Any]] = json.loads(pair["samples"]) or [{}]
                results = [
                    await asyncio.to_thread(compare_sample, pair, sample) for sample in inputs
                ]
                with self.db:
                    self.db.execute(
                        """UPDATE review_checks SET finished=?,status=?,results=?
                     WHERE attempt=? AND status='pending'""",
                        (
                            current_time(),
                            classify_results(results),
                            json.dumps(results),
                            row["attempt"],
                        ),
                    )

    async def run_trial(
        self, actor: str, pr: int, revision: int, samples: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Keep each private simulation separate until its owner explicitly shares it.

        :param actor: Principal requesting the simulation.
        :param pr: Proposal number.
        :param revision: Frozen round being compared.
        :param samples: Selected inputs.
        :returns: Opaque trial IDs and paired reports.
        :raises ProtocolError: No sample was selected.
        """
        if not samples:
            raise ProtocolError("date_required", 422)
        pair = load_pair(self.db, pr, revision)
        reports: list[dict[str, Any]] = []
        for sample in samples:
            result = await asyncio.to_thread(compare_sample, pair, sample)
            trial = uuid4().hex
            with self.db:
                self.db.execute(
                    "INSERT INTO scratch_trials VALUES(?,?,?,?,?,?,0)",
                    (trial, pr, revision, actor, current_time(), json.dumps(result)),
                )
                self.db.execute("""DELETE FROM scratch_trials WHERE rowid IN (
                    SELECT rowid FROM (SELECT rowid, SUM(length(result)) OVER (ORDER BY rowid DESC) AS size
                    FROM scratch_trials) WHERE size>67108864 AND rowid!=(SELECT MAX(rowid) FROM scratch_trials))""")
            reports.append(dict(trial=trial, **result))
        return dict(results=reports)
