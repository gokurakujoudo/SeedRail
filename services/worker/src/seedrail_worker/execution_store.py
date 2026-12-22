"""Coordinate local Worker reservations and Wrapper facts in SQLite."""

import os
import sqlite3
from collections.abc import Generator
from contextlib import closing, contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path

from seedrail_contracts.worker_dispatch import DispatchRequest, ExecutionReport, FinishReason


def set_admission(root: Path, allowed: bool) -> None:
    """Overwrite one preallocated byte even when SQLite cannot grow its journal.

    :param root: Worker directory.
    :param allowed: True only on first setup or successful manual recovery.
    :returns: None.
    :raises OSError: Control storage is inaccessible.
    """
    with (root / "admission.flag").open("r+b", buffering=0) as flag:
        flag.write(b"1" if allowed else b"0")
        os.fsync(flag.fileno())


def check_admission(root: Path) -> str:
    """Check the independent storage latch.

    :param root: Worker directory.
    :returns: Diagnostic if the marker is missing its healthy byte.
    :raises OSError: The directory cannot be accessed.
    """
    return (
        ""
        if (root / "admission.flag").read_bytes() == b"1"
        else f"Storage failed at {root}. Check logs and the execution journal before manual recovery."
    )


def open_store(root: Path) -> sqlite3.Connection:
    """Open one short-lived connection to the Worker journal.

    :param root: Private Worker directory.
    :returns: Connection whose caller owns closure.
    :raises sqlite3.Error: The directory or database cannot be opened.
    """
    db = sqlite3.connect(root / "worker.sqlite")
    db.row_factory = sqlite3.Row
    return db


@contextmanager
def write_store(root: Path) -> Generator[sqlite3.Connection]:
    """Serialize claims, stop requests and the launch decision.

    :param root: Private Worker directory.
    :yields: Transaction that rolls back on failure.
    :raises sqlite3.Error: Locking or writing failed.
    """
    try:
        with closing(open_store(root)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db
    except sqlite3.Error:
        with suppress(OSError):
            set_admission(root, False)
        raise


def prepare_store(root: Path, worker: str) -> None:
    """Create an execution journal bound to one Worker identity.

    :param root: Private directory protected by the host lock.
    :param worker: Stable configured name.
    :returns: None.
    :raises ValueError: The directory belongs to another Worker.
    :raises sqlite3.Error: Schema initialization failed.
    """
    flag = root / "admission.flag"
    if not flag.exists():
        flag.write_bytes(b"0" if (root / "worker.sqlite").exists() else b"1")
    with write_store(root) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS identity_store(
            id INTEGER PRIMARY KEY, store_id TEXT, boot INTEGER)""")
        db.execute("INSERT OR IGNORE INTO identity_store VALUES(1,lower(hex(randomblob(16))),0)")
        db.execute("""CREATE TABLE IF NOT EXISTS withdrawals(
            source TEXT,eid INTEGER,seq INTEGER,request TEXT,PRIMARY KEY(source,eid,seq))""")
        db.execute("""CREATE TABLE IF NOT EXISTS worker(
            id INTEGER PRIMARY KEY, name TEXT, fault TEXT, since_at TEXT)""")
        db.execute("INSERT OR IGNORE INTO worker VALUES (1,?,'',NULL)", (worker,))
        owner = db.execute("SELECT name FROM worker").fetchone()[0]
        if owner != worker:
            raise ValueError(f"Worker {worker} cannot use {root}. It belongs to {owner}.")
        db.execute("""CREATE TABLE IF NOT EXISTS executions(
            source TEXT, eid INTEGER, ticket TEXT UNIQUE, request TEXT, report TEXT,
            cwd TEXT, logs TEXT, stop TEXT, claimed INTEGER DEFAULT 0, done INTEGER DEFAULT 0,
            revision INTEGER DEFAULT 1, confirmed INTEGER DEFAULT 0,
            PRIMARY KEY(source,eid))""")


def read_report(row: sqlite3.Row) -> ExecutionReport:
    """Decode the latest durable evidence.

    :param row: A reservation in this journal.
    :returns: Current report.
    :raises ValueError: Stored evidence is malformed.
    """
    return ExecutionReport.model_validate_json(row["report"])


def find_record(db: sqlite3.Connection, request: DispatchRequest) -> ExecutionReport | None:
    """Check identity before admitting a new command or returning an old result.

    :param db: Locked Worker journal.
    :param request: Exact frozen dispatch.
    :returns: Prior progress or None for an unseen ID.
    :raises ValueError: The same ID was used for a different request.
    :raises sqlite3.Error: The reservation could not be read.
    """
    if db.execute(
        "SELECT 1 FROM withdrawals WHERE source=? AND eid=? AND seq=?",
        (request.source, request.execution_id, request.dispatch_seq),
    ).fetchone():
        raise ValueError(
            f"Dispatch {request.dispatch_seq} for execution {request.execution_id} has been withdrawn."
        )
    row = db.execute(
        "SELECT * FROM executions WHERE source=? AND eid=?", (request.source, request.execution_id)
    ).fetchone()
    if not row:
        return None
    if DispatchRequest.model_validate_json(row["request"]) != request:
        raise ValueError(
            f"Execution {request.source}/{request.execution_id} already has a different command or version."
        )
    return read_report(row)


def save_report(db: sqlite3.Connection, report: ExecutionReport) -> None:
    """Preserve the first confirmed result under duplicate reports.

    :param db: Current journal transaction.
    :param report: Execution facts from the owner.
    :returns: None.
    :raises sqlite3.Error: Evidence could not be saved.
    """
    db.execute(
        "UPDATE executions SET revision=revision+1,report=?,done=? WHERE ticket=? AND done=0",
        (report.model_dump_json(), report.reason is not None, report.ticket),
    )


def record_fault(db: sqlite3.Connection, detail: str) -> None:
    """Latch admission closed until an operator verifies storage.

    :param db: Current journal transaction.
    :param detail: Sanitized storage diagnostic.
    :returns: None.
    :raises sqlite3.Error: The storage fault could not be persisted.
    """
    db.execute(
        "UPDATE worker SET fault=?,since_at=? WHERE fault=''",
        (detail, datetime.now(UTC).isoformat()),
    )


def finish_report(
    report: ExecutionReport, reason: FinishReason, detail: str = ""
) -> ExecutionReport:
    """Record a terminal observation without losing earlier evidence.

    :param report: Last observation of this attempt.
    :param reason: Confirmed outcome or refusal to start.
    :param detail: Operator diagnostic.
    :returns: A new report retaining the confirmed tree end if present.
    """
    return report.model_copy(
        update=dict(
            reason=reason, detail=detail, finished_at=report.finished_at or datetime.now(UTC)
        )
    )


class AdmissionClosed(RuntimeError):
    """Signal a storage failure before reservation."""
