"""Protect existing databases and refuse inconsistent runtime history."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from scenarios.pricing_scenario import EXCHANGE, OPEN_TIME, send_events
from seedrail_contracts.task_definitions import TaskSpec
from seedrail_scheduler.store.sqlite_scheduler import SQLiteScheduler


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
