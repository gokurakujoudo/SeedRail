"""Create a versioned SQLite WAL database without resetting existing application data."""

import sqlite3
import time
from pathlib import Path

SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS runtime_log (
    revision INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('inputs','frame','clock')),
    at TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE VIEW IF NOT EXISTS scheduler_frames AS
    SELECT revision AS frame_id, at, payload FROM runtime_log WHERE kind='frame';
CREATE TABLE IF NOT EXISTS task_versions (
    task_instance_id TEXT NOT NULL, as_of_date TEXT NOT NULL, task_instance_version INTEGER NOT NULL,
    seed_id TEXT, state TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY(task_instance_id,as_of_date,task_instance_version)
);
CREATE TABLE IF NOT EXISTS dependency_edges (
    task_instance_id TEXT NOT NULL, as_of_date TEXT NOT NULL, task_instance_version INTEGER NOT NULL,
    upstream_id TEXT NOT NULL, upstream_as_of_date TEXT NOT NULL,
    PRIMARY KEY(task_instance_id,as_of_date,task_instance_version,upstream_id,upstream_as_of_date),
    FOREIGN KEY(task_instance_id,as_of_date,task_instance_version) REFERENCES task_versions
);
CREATE TABLE IF NOT EXISTS task_executions (
    execution_id INTEGER PRIMARY KEY, task_instance_id TEXT NOT NULL, as_of_date TEXT NOT NULL,
    task_instance_version INTEGER NOT NULL, state TEXT NOT NULL, payload TEXT NOT NULL,
    FOREIGN KEY(task_instance_id,as_of_date,task_instance_version) REFERENCES task_versions
);
CREATE TABLE IF NOT EXISTS dispatch_intents (
    execution_id INTEGER PRIMARY KEY REFERENCES task_executions,
    frame_id INTEGER NOT NULL REFERENCES runtime_log,
    ordinal INTEGER NOT NULL, worker TEXT NOT NULL, UNIQUE(frame_id, ordinal)
);
CREATE TABLE IF NOT EXISTS hook_events (
    event_id INTEGER PRIMARY KEY, frame_id INTEGER NOT NULL REFERENCES runtime_log,
    topic TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS topic_events ON hook_events(topic,event_id);
CREATE TABLE IF NOT EXISTS hook_offsets (
    subscription TEXT PRIMARY KEY, topics TEXT NOT NULL,
    event_id INTEGER REFERENCES hook_events
);
CREATE TABLE service_identity (source TEXT PRIMARY KEY);
INSERT INTO service_identity VALUES(lower(hex(randomblob(16))));
CREATE TABLE worker_stores (name TEXT PRIMARY KEY,store_id TEXT,boot INTEGER,generation TEXT);
CREATE TABLE submissions (id TEXT PRIMARY KEY, request TEXT);
CREATE TABLE seed_results (id TEXT,task TEXT,receipt TEXT,PRIMARY KEY(id,task));
CREATE TABLE assignments (
    eid INTEGER,seq INTEGER,worker TEXT,dispatched_at TEXT NOT NULL,PRIMARY KEY(eid,seq));
CREATE TABLE operator_receipts (
    principal TEXT, request_id TEXT, command TEXT NOT NULL, receipt TEXT NOT NULL,
    PRIMARY KEY(principal,request_id));
CREATE TABLE temporary_owners (
    task TEXT, day TEXT, principal TEXT NOT NULL, PRIMARY KEY(task,day));
PRAGMA application_id=1397902412;
PRAGMA user_version=6;
COMMIT;
"""


def read_schema_version(path: Path) -> tuple[sqlite3.Connection, int]:
    """Reopen the initial connection after a transient SQLite recovery truncate failure.

    A hard exit on Windows can leave SQLite unable to truncate a mapped file
    on the next schema read. Never repeat application writes or schema setup.

    :param path: Local runtime database under the Scheduler's ownership lock.
    :returns: An open connection and the observed schema version.
    :raises sqlite3.Error: The first read failed persistently or for another reason.
    """
    delays = iter((0.03, 0.08, 0.2, 0.5, 1.0))
    db = sqlite3.connect(path, isolation_level=None)
    while True:
        try:
            return db, db.execute("PRAGMA user_version").fetchone()[0]
        except BaseException as error:
            db.close()
            delay = next(delays, None)
            if (
                isinstance(error, sqlite3.OperationalError)
                and getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_IOERR_TRUNCATE
                and delay is not None
            ):
                time.sleep(delay)
                # A missing database on retry must never look like a fresh install.
                db = sqlite3.connect(
                    path.resolve().as_uri() + "?mode=rw", uri=True, isolation_level=None
                )
                continue
            name = getattr(error, "sqlite_errorname", type(error).__name__)
            error.add_note(f"Cannot read the Scheduler schema at {path}. Error: {name}.")
            raise


def open_database(path: Path) -> sqlite3.Connection:
    """Open the scheduler database or initialize an empty file.

    :param path: On-disk file in a writable local directory.
    :returns: A connection with explicit transaction boundaries and foreign keys.
    :raises sqlite3.Error: SQLite cannot open the file or initialize the schema.
    :raises ValueError: The file has an unknown schema or cannot use WAL.
    """
    db, version = read_schema_version(path)
    try:
        identity = db.execute("PRAGMA application_id").fetchone()[0]
        if (identity, version) != (1397902412, 6) and (
            identity or version or db.execute("SELECT 1 FROM sqlite_master").fetchone()
        ):
            raise ValueError(
                f"Cannot open {path} as a SeedRail runtime database. Schema version: {version}."
            )
        if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
            raise ValueError(f"SQLite WAL is unavailable for {path}. Choose a local database file.")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        if not version:
            db.executescript(SCHEMA)
        db.execute(
            "CREATE TABLE IF NOT EXISTS repair_links "
            "(temporary_id INTEGER PRIMARY KEY, formal_id INTEGER NOT NULL)"
        )
        db.execute("CREATE INDEX IF NOT EXISTS formal_links ON repair_links(formal_id)")
        return db
    except BaseException:
        db.close()
        raise
