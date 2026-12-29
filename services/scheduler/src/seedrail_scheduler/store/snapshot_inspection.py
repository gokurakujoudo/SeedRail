"""Inspect a sealed local Scheduler journal without letting SQLite touch the source."""

import ctypes
import re
import shutil
import sqlite3
import stat
from collections import Counter
from contextlib import ExitStack, closing
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import TypeAdapter
from seedrail_scheduler.domain.execution_records import TaskExecution

from .sqlite_scheduler import SQLiteScheduler

_RELEASE = "0.0.15"
_SCHEMA = 6
_APPLICATION = 1397902412
_KERNEL = ctypes.WinDLL("kernel32", use_last_error=True)
_KERNEL.CreateFileW.restype = ctypes.c_void_p
_EXECUTION = TypeAdapter(TaskExecution)


class SnapshotError(ValueError):
    """Describe a public failure without exposing command text or local settings."""


def _hold_file(stack: ExitStack, path: Path) -> None:
    """Prevent a writer from opening, changing or replacing a frozen file.

    :param stack: Hold every handle until the complete snapshot has been copied.
    :param path: Existing local file, opened for read access with read sharing only.
    :returns: None.
    :raises SnapshotError: A writer or a Windows access rule prevents a stable read.
    """
    # GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING. Never create even a lock file.
    handle = _KERNEL.CreateFileW(str(path), 0x80000000, 1, None, 3, 0, None)
    if handle == ctypes.c_void_p(-1).value:
        raise SnapshotError("Cannot exclude an active writer. Check shutdown and file access.")
    stack.callback(_KERNEL.CloseHandle, ctypes.c_void_p(handle))


def _copy_files(path: Path, target: Path) -> dict[str, str | None]:
    """Copy the complete WAL set under read guards and preserve the original sidecars.

    :param path: Original file or a sealed archive.
    :param target: Empty temporary destination.
    :returns: SHA-256 digests with explicit absences for optional sidecars.
    :raises OSError: A file could not be read or staged.
    :raises SnapshotError: The location or archive cannot be inspected safely.
    """
    path = path.absolute()
    if len(path.drive) != 2 or _KERNEL.GetDriveTypeW(path.anchor) not in (2, 3, 6):
        raise SnapshotError("Select a local Scheduler file on this computer.")
    for folder in reversed(path.parents):
        if folder.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise SnapshotError("Choose a local deployment without directory links.")
    files: dict[str, str | None] = dict(main=None, wal=None, shm=None)
    with ExitStack() as stack:
        for key, suffix in (
            ("main", ""),
            ("owner", ".lock"),
            ("wal", "-wal"),
            ("shm", "-shm"),
            ("rollback", "-journal"),
        ):
            source = Path(str(path) + suffix)
            try:
                metadata = source.lstat()
            except FileNotFoundError:
                if key == "main":
                    raise SnapshotError("The Scheduler snapshot is missing.") from None
                continue
            if key == "rollback":
                raise SnapshotError("A rollback journal remains. Check the offline backup.")
            if metadata.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise SnapshotError("Choose local database files without links.")
            _hold_file(stack, source)
            if key == "owner":
                continue
            staged = Path(str(target) + suffix)
            shutil.copyfile(source, staged)
            with staged.open("rb") as stream:
                files[key] = file_digest(stream, "sha256").hexdigest()
    # The WAL contains committed pages. Its shared memory index is machine-local.
    Path(str(target) + "-shm").unlink(missing_ok=True)
    return files


def _verify_book(db: sqlite3.Connection, source: str, revision: int) -> None:
    """Validate a private copy before any replay can initialize storage.

    :param db: Connection to the staged database.
    :param source: Known deployment ID.
    :param revision: Last committed revision, including inputs and clock records.
    :returns: None after checking the application, schema, identity and journal.
    :raises SnapshotError: The archive is incomplete, incompatible or inconsistent.
    :raises sqlite3.Error: SQLite could not read its catalog.
    """
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA query_only=ON")
    application = db.execute("PRAGMA application_id").fetchone()[0]
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if (application, version) != (_APPLICATION, _SCHEMA):
        raise SnapshotError(
            f"Found application {application} and format {version}. "
            f"Expected {_APPLICATION} and format {_SCHEMA}. Keep the original files."
        )
    if db.execute("SELECT source FROM service_identity").fetchall() != [(source,)]:
        raise SnapshotError("The deployment identity differs from the shutdown record.")
    if db.execute("SELECT coalesce(max(revision),0) FROM runtime_log").fetchone()[0] != revision:
        raise SnapshotError("The final revision differs. Check the stop time and WAL file.")
    if (
        db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
        or db.execute("PRAGMA foreign_key_check").fetchone()
    ):
        raise SnapshotError("SQLite integrity checks failed. Preserve the backup for review.")


def _compare_attempts(db: sqlite3.Connection, desk: SQLiteScheduler) -> Counter[str]:
    """Compare replayed attempts and reservations with the persistent indexes.

    :param db: Independent query connection to the staged file.
    :param desk: Replayed decisions, including accepted orders.
    :returns: Outstanding bookings by Worker, including acknowledged commands.
    :raises SnapshotError: An attempt, pending dispatch or booking disagrees.
    :raises sqlite3.Error: A stored execution cannot be read.
    """
    attempts = desk.executions
    rows = db.execute(
        "SELECT execution_id,task_instance_id,as_of_date,task_instance_version,state,payload "
        "FROM task_executions ORDER BY execution_id"
    )
    booked: Counter[str] = Counter()
    outstanding: list[tuple[int, str, int, int]] = []
    for row, eid in zip(rows, sorted(attempts), strict=True):
        attempt = attempts[eid]
        if row != (
            eid,
            attempt.key.task_instance_id,
            attempt.key.as_of_date.isoformat(),
            attempt.task_instance_version,
            attempt.state,
            _EXECUTION.dump_json(attempt).decode(),
        ):
            raise SnapshotError("A stored execution differs from the replay.")
        if attempt.worker is not None and attempt.finished_at is None:
            booked[attempt.worker] += 1
            if not attempt.accepted_at and not attempt.started_at:
                outstanding.append((eid, attempt.worker, eid, attempt.dispatch_seq))
    # A valid foreign key alone cannot distinguish a dispatch from another
    # revision, a different ordinal in that frame, or a prior assignment.
    pending = db.execute(
        """SELECT i.execution_id, i.worker,
                  json_extract(r.payload,'$.dispatches[' || i.ordinal || '].execution_id'),
                  json_extract(r.payload,'$.dispatches[' || i.ordinal || '].dispatch_seq')
           FROM dispatch_intents i LEFT JOIN runtime_log r
             ON i.frame_id=r.revision AND r.kind='frame' AND i.ordinal>=0
           ORDER BY i.execution_id"""
    ).fetchall()
    if pending != outstanding:
        raise SnapshotError("The pending dispatch index differs from the replay.")
    return booked


def _replay_book(db: sqlite3.Connection, target: Path) -> dict[str, object]:
    """Reconstruct decisions without service startup, hook delivery or Worker calls.

    :param db: Independent connection to the staged journal.
    :param target: Temporary database already checked against its seal.
    :returns: Counts, last decision frame, next live timer and subscriber positions.
    :raises SnapshotError: Replaying the journal changed reservations or subscriptions.
    :raises sqlite3.Error: A stored decision cannot be read.
    """
    last_frame = db.execute(
        "SELECT coalesce(max(revision),0) FROM runtime_log WHERE kind='frame'"
    ).fetchone()[0]
    query = (
        "SELECT subscription,topics,coalesce(event_id,0) FROM hook_offsets ORDER BY subscription"
    )
    offsets = db.execute(query).fetchall()
    # SQLiteScheduler checks every encoded frame, including next_at and occupancy.
    # ServiceRuntime would append offline heartbeats, changing the revision.
    with SQLiteScheduler(target) as desk:
        bindings = _compare_attempts(db, desk)
        if last_frame and Counter(desk.current_frame.occupied) != bindings:
            raise SnapshotError("Worker reservations differ from the final frame.")
        wake = desk.get_next_time()
        count = len(desk.executions)
    if db.execute(query).fetchall() != offsets:
        raise SnapshotError("The replay changed subscription positions.")
    return dict(
        last_frame=last_frame,
        next_wake=wake.isoformat() if wake else None,
        executions=count,
        bindings=bindings.total(),
        subscriptions=[row[2] for row in offsets],
    )


def _check_snapshot(
    path: Path, source: object, revision: object, reference: dict[str, object] | None
) -> dict[str, object]:
    """Keep the entire inspection inside a disposable local directory.

    :param path: Stopped original when sealing or frozen candidate when inspecting.
    :param source: Runtime identity from a separate deployment record.
    :param revision: Known last revision at shutdown.
    :param reference: Independently saved file inventory, omitted only when sealing.
    :returns: Either a seal or a verified replay summary.
    :raises SnapshotError: The reference, files or replay failed validation.
    """
    if not isinstance(source, str) or not re.fullmatch("[0-9a-f]{32}", source):
        raise SnapshotError("Supply the Scheduler identity recorded at shutdown.")
    if type(revision) is not int or revision < 0:
        raise SnapshotError("Supply the nonnegative revision recorded at shutdown.")
    try:
        with TemporaryDirectory(prefix="seedrail-inspection-") as folder:
            target = Path(folder) / "journal.sqlite"
            files = _copy_files(path, target)
            info = dict(release=_RELEASE, source=source, revision=revision)
            seal: dict[str, object] = dict(**info, stopped=True, files=files)
            if reference is not None and (
                reference.get("stopped") is not True or reference != seal
            ):
                raise SnapshotError(
                    "Check the release, shutdown record and complete WAL inventory."
                )
            with closing(sqlite3.connect(target)) as db:
                _verify_book(db, source, revision)
                if reference is None:
                    return seal
                return dict(**info, verified=True, schema=_SCHEMA, **_replay_book(db, target))
    except SnapshotError:
        raise
    except Exception:
        # Input decoding can include entire commands or field values in its error.
        raise SnapshotError("Cannot read or replay this backup. Check the frozen files.") from None


def snapshot_reference(path: Path, source: str, revision: int) -> dict[str, object]:
    """Seal the original after shutdown using an independently confirmed stop point.

    :param path: Stopped original Scheduler journal, never a candidate copy.
    :param source: Confirmed source of the original deployment.
    :param revision: Last committed revision, distinct from the maintenance frame.
    :returns: File inventory to store separately from the backup under access control.
    :raises SnapshotError: The archive cannot be sealed.
    """
    return _check_snapshot(path, source, revision, None)


def inspect_snapshot(path: Path, reference: dict[str, object]) -> dict[str, object]:
    """Check an offline copy against its original shutdown inventory and replay its history.

    :param path: Backup of the Scheduler database with all sealed sidecars.
    :param reference: Trusted inventory recorded on the stopped source deployment.
    :returns: Recovery evidence for this backup only.
    :raises SnapshotError: The evidence is incomplete or replay failed.
    """
    return _check_snapshot(path, reference.get("source"), reference.get("revision"), reference)
