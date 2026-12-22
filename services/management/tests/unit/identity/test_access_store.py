"""Protect the orchestration database from accidental Management writes."""

import sqlite3
from contextlib import closing

import pytest
from seedrail_management.identity.access_store import AccessStore


def test_foreign_database(tmp_path):
    """Reject a Worker or Scheduler path before creating Management tables.

    :param tmp_path: Test-owned journal directory.
    :returns: None.
    """
    file = tmp_path / "other.db"
    with closing(sqlite3.connect(file)) as db:
        db.execute("CREATE TABLE executions(id INTEGER PRIMARY KEY)")
    with pytest.raises(ValueError, match="Management"):
        AccessStore(file)
    with closing(sqlite3.connect(file)) as db:
        assert db.execute("SELECT name FROM sqlite_master").fetchall() == [("executions",)]
