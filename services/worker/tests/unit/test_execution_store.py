"""Verify that a failed journal transaction cannot silently reopen admission."""

import sqlite3

import pytest
from seedrail_worker.execution_store import write_store
from seedrail_worker.local_worker import LocalWorker
from worker_examples import build_request


def test_failed_journal(tmp_path):
    """Keep admission blocked even when the fault transaction rolls back.

    :param tmp_path: Real SQLite storage.
    :returns: None.
    """
    with LocalWorker(tmp_path, "pricing", 2) as worker:
        with pytest.raises(sqlite3.OperationalError):
            with write_store(tmp_path) as db:
                db.execute("UPDATE worker SET fault='full'")
                db.execute("INSERT INTO unavailable VALUES (1)")
        with pytest.raises(RuntimeError, match="Storage failed"):
            worker.submit_request(build_request())
        assert not worker.query_execution("daily", 1)
    with LocalWorker(tmp_path, "pricing", 2) as worker:
        assert not worker.read_health().available
        assert worker.refresh_status().available == 2
    (tmp_path / "admission.flag").unlink()
    with LocalWorker(tmp_path, "pricing", 2) as worker:
        assert not worker.read_health().available
        assert worker.refresh_status().available == 2
