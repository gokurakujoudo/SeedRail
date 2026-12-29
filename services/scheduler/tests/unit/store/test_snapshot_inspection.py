"""Check a stopped pricing journal without opening the original with SQLite."""

import json
import shutil
import socket
import sqlite3
import subprocess
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import pytest
from scenarios.pricing_scenario import EXCHANGE, LOCAL_WORKER, MINUTE, OPEN_TIME, send_events
from seedrail_contracts.task_definitions import TaskSpec
from seedrail_scheduler.domain.execution_records import ExecutionAccepted, ExecutionStarted
from seedrail_scheduler.store.hook_delivery import HookDispatcher, HookSubscription
from seedrail_scheduler.store.snapshot_inspection import (
    SnapshotError,
    inspect_snapshot,
    snapshot_reference,
)
from seedrail_scheduler.store.sqlite_scheduler import SQLiteScheduler


def read_files(root: Path) -> dict[str, bytes]:
    """Read all fixture files including unexpected journals, locks and sidecars.

    :param root: Dedicated storage directory.
    :returns: File names and original bytes.
    """
    return {file.name: file.read_bytes() for file in root.iterdir()}


def get_identity(path: Path) -> str:
    """Read the deployment identity before testing any offline commands.

    :param path: Test-owned Scheduler database.
    :returns: Original identity.
    """
    with closing(sqlite3.connect(path)) as db:
        return db.execute("SELECT source FROM service_identity").fetchone()[0]


def create_archive(root: Path) -> tuple[Path, str]:
    """Capture the bytes that an interrupted writer would leave behind.

    :param root: Disposable journal directory.
    :returns: Frozen file set and the runtime ID known before dispatch.
    """
    original = root / "live.sqlite"
    archive = root / "archive" / "prices #1.sqlite"
    archive.parent.mkdir()
    with SQLiteScheduler(original) as desk:
        source = get_identity(original)
        send_events(desk, OPEN_TIME, LOCAL_WORKER, TaskSpec(EXCHANGE, argv=("private-value",)))
        send_events(desk, OPEN_TIME, ExecutionAccepted(1))
        desk.post_events(OPEN_TIME + MINUTE, ExecutionStarted(1))
        delivered = []
        desk.hooks.deliver_pending(HookSubscription("settlement", delivered.append), limit=1)
        assert delivered[0].event_id == 1 and not desk.list_pending_dispatches()
        for suffix in ("", "-wal", "-shm"):
            shutil.copyfile(str(original) + suffix, str(archive) + suffix)
    return archive, source


def test_replay_held_quote(tmp_path: Path) -> None:
    """Keep an accepted quote reserved and report its scheduled start without delivering it.

    :param tmp_path: Private deployment with a pending event beyond the final frame.
    :returns: None.
    :raises AssertionError: Replay contacts a service or changes the frozen transaction.
    """
    path, source = create_archive(tmp_path)
    before = read_files(path.parent)
    files = {
        name: sha256(before[path.name + suffix]).hexdigest()
        for name, suffix in (("main", ""), ("wal", "-wal"), ("shm", "-shm"))
    }
    unexpected = AssertionError("Offline inspection must never contact a service.")
    with (
        patch.object(socket, "socket", side_effect=unexpected),
        patch.object(subprocess, "Popen", side_effect=unexpected),
        patch.object(HookDispatcher, "deliver_pending", side_effect=unexpected),
    ):
        seal = snapshot_reference(path, source, 5)
        assert seal == dict(release="0.0.15", source=source, revision=5, stopped=True, files=files)
        report = inspect_snapshot(path, json.loads(json.dumps(seal)))
    assert report == dict(
        verified=True,
        release="0.0.15",
        source=source,
        schema=6,
        revision=5,
        last_frame=4,
        executions=1,
        bindings=1,
        next_wake=(OPEN_TIME + MINUTE).isoformat(),
        subscriptions=[1],
    )
    assert read_files(path.parent) == before
    assert "private-value" not in json.dumps(report)


def test_check_closed_book(tmp_path: Path) -> None:
    """Accept a checkpointed journal and distinguish empty, dispatched and timed work.

    :param tmp_path: Test root for a clean shutdown.
    :returns: None.
    :raises AssertionError: Missing sidecars are mistaken for missing data.
    """
    path = tmp_path / "work.sqlite"
    with SQLiteScheduler(path):
        source = get_identity(path)
    empty = snapshot_reference(path, source, 0)
    assert empty["files"] == dict(main=sha256(path.read_bytes()).hexdigest(), wal=None, shm=None)
    report = inspect_snapshot(path, empty)
    assert report["next_wake"] is None and report["last_frame"] == report["executions"] == 0
    assert not report["bindings"] and not report["subscriptions"]
    with SQLiteScheduler(path) as desk:
        send_events(desk, OPEN_TIME, LOCAL_WORKER, TaskSpec(EXCHANGE))
    initial = inspect_snapshot(path, snapshot_reference(path, source, 2))
    assert initial["bindings"] == initial["executions"] == 1 and initial["next_wake"] is None
    with pytest.raises(SnapshotError, match="inventory"):
        inspect_snapshot(path, empty)


def test_reject_unsealed_input(tmp_path: Path) -> None:
    """Refuse active hosts, old databases and incomplete operator declarations.

    :param tmp_path: Local Scheduler and its lock.
    :returns: None.
    :raises AssertionError: The command touches source bytes or blesses a live database.
    """
    path = tmp_path / "work.sqlite"
    with SQLiteScheduler(path):
        source = get_identity(path)
        with pytest.raises(SnapshotError, match="writer"):
            snapshot_reference(path, source, 0)
    before = read_files(tmp_path)
    with Path(str(path) + ".lock").open("a+b") as owner:
        with pytest.raises(SnapshotError, match="writer"):
            snapshot_reference(path, source, 0)
    with pytest.raises(SnapshotError, match="identity"):
        snapshot_reference(path, "f" * 32, 0)
    with pytest.raises(SnapshotError, match="revision"):
        snapshot_reference(path, source, 1)
    ref = snapshot_reference(path, source, 0)
    for edit in (
        {"stopped": False},
        {"stopped": 1},
        {"release": "0.0.14"},
        {"revision": False},
        {"revision": -1},
        {"files": {}},
        {"source": None},
    ):
        with pytest.raises(SnapshotError):
            inspect_snapshot(path, ref | edit)
    assert path.read_bytes() == before[path.name] and owner.closed
    rollback = Path(str(path) + "-journal")
    rollback.write_bytes(b"pending")
    with pytest.raises(SnapshotError, match="rollback"):
        snapshot_reference(path, source, 0)
    assert rollback.read_bytes() == b"pending"
    with pytest.raises(SnapshotError, match="local"):
        snapshot_reference(Path(r"\\invalid\volume\prices.sqlite"), source, 0)


@pytest.mark.parametrize("damage", ["missing", "other", "truncated"])
def test_require_wal(tmp_path: Path, damage: str) -> None:
    """Detect an incomplete or unrelated WAL before SQLite can silently ignore it.

    :param tmp_path: Snapshot artifact and independent worker directory.
    :param damage: Omitted, replaced or short sidecar.
    :returns: None.
    :raises AssertionError: The candidate changes during rejection or replay starts.
    """
    path, source = create_archive(tmp_path)
    ref = snapshot_reference(path, source, 5)
    wal = Path(str(path) + "-wal")
    if damage == "missing":
        wal.unlink()
    elif damage == "other":
        wal.write_bytes(b"private-value")
    else:
        wal.write_bytes(wal.read_bytes()[:32])
    before = read_files(path.parent)
    with (
        patch.object(SQLiteScheduler, "__init__", side_effect=AssertionError("Unexpected replay")),
        pytest.raises(SnapshotError, match="inventory") as failure,
    ):
        inspect_snapshot(path, ref)
    assert read_files(path.parent) == before and "private-value" not in str(failure.value)


@pytest.mark.parametrize(
    ("fault", "expected"),
    [
        ("PRAGMA user_version=5", "format 5"),
        ("PRAGMA application_id=1", "application"),
        ("UPDATE task_executions SET state='Failure'", "execution"),
        ("DELETE FROM dispatch_intents", "dispatch"),
        ("UPDATE dispatch_intents SET frame_id=1", "dispatch"),
        ("UPDATE dispatch_intents SET ordinal=4", "dispatch"),
        ("UPDATE runtime_log SET payload='private-value' WHERE kind='inputs'", "replay"),
        ("UPDATE runtime_log SET payload='{}' WHERE kind='frame'", "replay"),
        ("INSERT INTO hook_offsets VALUES('x','y',999)", "integrity"),
    ],
)
def test_reject_inconsistent_book(tmp_path: Path, fault: str, expected: str) -> None:
    """Reject a sealed but internally inconsistent journal without printing its payload.

    :param tmp_path: Closed market journal.
    :param fault: One alteration made before the inspection.
    :param expected: Public error category.
    :returns: None.
    :raises AssertionError: Validation obscures the reason or writes to the frozen journal.
    """
    path = tmp_path / "private-value.sqlite"
    with SQLiteScheduler(path) as desk:
        send_events(desk, OPEN_TIME, LOCAL_WORKER, TaskSpec(EXCHANGE))
    source = get_identity(path)
    with closing(sqlite3.connect(path)) as raw, raw:
        raw.execute("PRAGMA foreign_keys=OFF")
        raw.execute(fault)
    before = read_files(tmp_path)
    with pytest.raises(SnapshotError, match=expected) as failure:
        seal = snapshot_reference(path, source, 2)
        inspect_snapshot(path, seal)
    assert "private-value" not in str(failure.value)
    assert read_files(tmp_path) == before


def test_protect_unchanged_revision(tmp_path: Path) -> None:
    """Keep a subscription checkpoint even when the Scheduler revision did not move.

    :param tmp_path: Private pricing journal and snapshot archive.
    :returns: None.
    :raises AssertionError: Missing WAL silently rolls a consumer back to the beginning.
    """
    original = tmp_path / "pricing.sqlite"
    archive = tmp_path / "snapshot.sqlite"
    with SQLiteScheduler(original) as desk:
        send_events(desk, OPEN_TIME, LOCAL_WORKER, TaskSpec(EXCHANGE))
    source = get_identity(original)
    delivered = []
    with SQLiteScheduler(original) as desk:
        desk.hooks.deliver_pending(HookSubscription("statements", delivered.append), limit=1)
        for suffix in ("", "-wal", "-shm"):
            shutil.copyfile(str(original) + suffix, str(archive) + suffix)
    seal = snapshot_reference(archive, source, 2)
    assert inspect_snapshot(archive, seal)["subscriptions"] == [1]
    Path(str(archive) + "-wal").unlink()
    with closing(sqlite3.connect(archive.as_uri() + "?immutable=1", uri=True)) as raw:
        assert raw.execute("SELECT max(revision) FROM runtime_log").fetchone() == (2,)
        assert raw.execute("SELECT count(*) FROM hook_offsets").fetchone() == (0,)
    before = read_files(tmp_path)
    with pytest.raises(SnapshotError, match="inventory"):
        inspect_snapshot(archive, seal)
    assert read_files(tmp_path) == before
