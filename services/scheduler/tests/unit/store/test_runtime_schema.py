"""Protect existing databases and refuse inconsistent runtime history."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from scenarios.pricing_scenario import EXCHANGE, OPEN_TIME, send_events
from seedrail_contracts.task_definitions import TaskSpec
from seedrail_scheduler.store import runtime_schema
from seedrail_scheduler.store.sqlite_scheduler import SQLiteScheduler


@pytest.mark.parametrize(
    ("failures", "code", "statement", "opens", "relocate"),
    [
        (2, sqlite3.SQLITE_IOERR_TRUNCATE, "PRAGMA user_version", 3, False),
        (99, sqlite3.SQLITE_IOERR_TRUNCATE, "PRAGMA user_version", 6, False),
        (1, sqlite3.SQLITE_IOERR_READ, "PRAGMA user_version", 1, False),
        (1, sqlite3.SQLITE_IOERR_TRUNCATE, "PRAGMA journal_mode=WAL", 1, False),
        (1, sqlite3.SQLITE_IOERR_TRUNCATE, "PRAGMA user_version", 1, True),
    ],
)
def test_reopen_quote_store(tmp_path, monkeypatch, failures, code, statement, opens, relocate):
    """Retry only the initial truncate race after a forced Scheduler shutdown.

    :param tmp_path: Private persisted pricing journal.
    :param monkeypatch: Intercept just the indicated SQLite operation.
    :param failures: Number of transient or persistent failures.
    :param code: Extended SQLite error, including a separate read fault.
    :param statement: First schema read or later journal configuration.
    :param opens: Expected attempts with a new connection each time.
    :param relocate: Move the database away between the first read and the retry.
    :returns: None.
    :raises AssertionError: A write was retried or the restored quote disappeared.
    """
    path = tmp_path / "friday #1.db"
    with SQLiteScheduler(path) as original:
        send_events(original, OPEN_TIME, TaskSpec(EXCHANGE))
    connect = sqlite3.connect
    connections = []
    waits = []

    class InterruptedConnection(sqlite3.Connection):
        """Interrupt the first schema read or a later statement on real connections."""

        def execute_statement(self, sql, *args):
            """Inject one known failure before delegating to SQLite.

            :param sql: Actual application statement.
            :param args: Bound SQL values.
            :returns: Live SQLite cursor.
            :raises sqlite3.OperationalError: The simulated storage fault.
            :raises sqlite3.Error: An underlying SQLite failure.
            """
            if sql == statement and len(connections) <= failures:
                error = sqlite3.OperationalError("The pricing journal is unavailable.")
                error.sqlite_errorcode = code
                error.sqlite_errorname = "injected storage fault"
                raise error
            return super().execute(sql, *args)

        execute = execute_statement

    def open_connection(*args, **kwargs):
        """Count independent connections, including those closed after a failure.

        :param args: Database path.
        :param kwargs: SQLite options.
        :returns: New connection for one opening attempt.
        :raises sqlite3.Error: Connection setup failed.
        """
        db = connect(*args, factory=InterruptedConnection, **kwargs)
        connections.append(db)
        return db

    def record_backoff(seconds):
        """Check that recovery releases the journal while waiting.

        :param seconds: Requested delay before the next open.
        :returns: None.
        :raises AssertionError: The failed connection is still usable.
        :raises OSError: The journal could not be moved.
        """
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            connections[-1].execute("SELECT 1")
        waits.append(seconds)
        if relocate:
            path.rename(tmp_path / "archived.db")

    monkeypatch.setattr(sqlite3, "connect", open_connection)
    monkeypatch.setattr(runtime_schema.time, "sleep", record_backoff)
    if relocate:
        with pytest.raises(sqlite3.OperationalError) as error:
            runtime_schema.open_database(path)
        assert error.value.sqlite_errorcode == sqlite3.SQLITE_CANTOPEN
        assert not path.exists()
    elif failures < opens:
        with SQLiteScheduler(path) as recovered:
            assert EXCHANGE in recovered.tasks
    else:
        with pytest.raises(sqlite3.OperationalError) as error:
            runtime_schema.open_database(path)
        assert error.value.sqlite_errorcode == code
        if statement == "PRAGMA user_version":
            note = error.value.__notes__[0]
            assert str(path) in note and "injected storage fault" in note
    assert waits == [0.03, 0.08, 0.2, 0.5, 1.0][: opens - 1 + int(relocate)]
    assert len(connections) == opens
    for db in connections:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            db.execute("SELECT 1")


def test_preserve_earlier_schema(tmp_path):
    """Reject a closed SeedRail database without converting its schema in place.

    :param tmp_path: Empty storage for a test-owned database header and market data.
    :returns: None.
    :raises AssertionError: Refusing the older schema changes the input or creates a journal.
    """
    path = tmp_path / "previous.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(
            "PRAGMA application_id=1397902412; PRAGMA user_version=5;"
            "CREATE TABLE prices(symbol TEXT); INSERT INTO prices VALUES('UK');"
        )
    original = path.read_bytes()
    with pytest.raises(ValueError, match="Schema version: 5"):
        SQLiteScheduler(path)
    assert path.read_bytes() == original and list(tmp_path.iterdir()) == [path]


def test_refuse_foreign_database(tmp_path):
    """Leave an unrelated market database intact and require WAL on disk.

    :param tmp_path: Scratch directory owned by the test.
    :returns: None.
    :raises AssertionError: The scheduler accepts an incompatible database.
    """
    db = tmp_path / "market.db"
    with closing(sqlite3.connect(db)) as raw:
        raw.execute("CREATE TABLE prices(symbol TEXT)")
    with pytest.raises(ValueError, match="Schema version"):
        SQLiteScheduler(db)
    with closing(sqlite3.connect(db)) as raw:
        assert raw.execute("SELECT name FROM sqlite_master").fetchall() == [("prices",)]
    with pytest.raises(ValueError, match="WAL"):
        SQLiteScheduler(Path(":memory:"))


@pytest.mark.parametrize("damage", ["gap", "decision"])
def test_detect_incomplete_journal(tmp_path, damage):
    """Stop on missing inputs or a different recorded dispatch decision.

    :param tmp_path: Temporary runtime file directory.
    :param damage: Defect introduced in the committed log.
    :returns: None.
    :raises AssertionError: An inconsistent log silently opens as a live scheduler.
    """
    db = tmp_path / "recovery.db"
    with SQLiteScheduler(db) as desk:
        send_events(desk, OPEN_TIME, TaskSpec(EXCHANGE))
    with closing(sqlite3.connect(db)) as raw, raw:
        if damage == "gap":
            raw.execute("DELETE FROM runtime_log WHERE revision=1")
        else:
            raw.execute("UPDATE runtime_log SET payload='{}' WHERE kind='frame'")
    with pytest.raises(ValueError, match="history|diverged"):
        SQLiteScheduler(db)
