"""Refuse unsafe source paths and detect a replay that changes the recovery point."""

import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from scenarios.pricing_scenario import EXCHANGE, LOCAL_WORKER, MINUTE, OPEN_TIME, send_events
from seedrail_contracts.task_definitions import TaskSpec
from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted
from seedrail_scheduler.store.snapshot_inspection import (
    SnapshotError,
    inspect_snapshot,
    snapshot_reference,
)
from seedrail_scheduler.store.sqlite_scheduler import SQLiteScheduler
from unit.store.test_snapshot_inspection import get_identity, read_files


@pytest.mark.parametrize("link", ["folder", "main", "absent"])
def test_refuse_links(tmp_path: Path, link: str) -> None:
    """Reject links before following them, even when the account cannot create a junction.

    :param tmp_path: Local archive directory.
    :param link: Path component reported as a Windows reparse point or a missing file.
    :returns: None.
    :raises AssertionError: A rejected input causes a database or journal to appear.
    """
    path = tmp_path / "prices.sqlite"
    target = {"folder": tmp_path, "main": path, "absent": None}[link]
    lstat = Path.lstat

    def emulate_junction(candidate):
        """Return a reparse point for exactly one path.

        :param candidate: File examined before opening.
        :returns: Windows attributes or the normal file status.
        """
        if candidate == target:
            return SimpleNamespace(st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        return lstat(candidate)

    error = "links" if target else "missing"
    with patch.object(Path, "lstat", emulate_junction), pytest.raises(SnapshotError, match=error):
        snapshot_reference(path, "a" * 32, 0)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("fault", ["subscriptions", "reservations"])
def test_reject_replay_drift(tmp_path: Path, fault: str) -> None:
    """Reject a changed booking count or offset after otherwise valid recovery.

    :param tmp_path: Closed journal with a finished attempt.
    :param fault: Isolated change to the temporary replay.
    :returns: None.
    :raises AssertionError: A replay touches source data or leaves working files.
    """
    path = tmp_path / "prices.sqlite"
    with SQLiteScheduler(path) as desk:
        send_events(desk, OPEN_TIME, LOCAL_WORKER, TaskSpec(EXCHANGE))
        send_events(desk, OPEN_TIME + MINUTE, ExecutionStarted(1), ExecutionFinished(1, 2))
    ref = snapshot_reference(path, get_identity(path), 4)
    result = inspect_snapshot(path, ref)
    assert result["executions"] == 1 and result["bindings"] == 0
    assert result["last_frame"] == 4 and result["next_wake"] is None
    original = read_files(tmp_path)
    work = []
    initialize = SQLiteScheduler.__init__

    def change_copy(scheduler, staged):
        """Inject a fault after replay while keeping all originals untouched.

        :param scheduler: Isolated step scheduler.
        :param staged: Temporary database.
        :returns: None.
        :raises AssertionError: The operation attempts to reopen the original.
        """
        work.append(staged)
        assert staged.parent != path.parent
        initialize(scheduler, staged)
        if fault == "reservations":
            scheduler.current_frame.occupied["local"] = 1
        else:
            with closing(sqlite3.connect(staged)) as db, db:
                db.execute("INSERT INTO hook_offsets VALUES('settlement','trade',NULL)")

    with (
        patch.object(SQLiteScheduler, "__init__", change_copy),
        pytest.raises(SnapshotError, match=fault[:8]),
    ):
        inspect_snapshot(path, ref)
    assert read_files(tmp_path) == original
    assert len(work) == 1 and not work[0].parent.exists()


@pytest.mark.parametrize(("revision", "ordinal"), [(1, 0), (2, -1)])
def test_stale_intent(tmp_path: Path, revision: int, ordinal: int) -> None:
    """Reject an extra dispatch intent even when it references no valid frame slot.

    :param tmp_path: Archive of a finished execution with no reservations.
    :param revision: Existing input or completed frame.
    :param ordinal: Dispatch position that cannot belong to the finished execution.
    :returns: None.
    :raises AssertionError: The inspection accepts a stale binding or changes the original.
    """
    path = tmp_path / "prices.sqlite"
    with SQLiteScheduler(path) as desk:
        send_events(desk, OPEN_TIME, LOCAL_WORKER, TaskSpec(EXCHANGE))
        send_events(desk, OPEN_TIME + MINUTE, ExecutionStarted(1), ExecutionFinished(1, 2))
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO dispatch_intents VALUES(1,?,?,'local')", (revision, ordinal))
    reference = snapshot_reference(path, get_identity(path), 4)
    original = read_files(tmp_path)
    with pytest.raises(SnapshotError, match="pending dispatch"):
        inspect_snapshot(path, reference)
    assert read_files(tmp_path) == original
