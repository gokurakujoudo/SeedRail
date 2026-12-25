"""Host a local Worker without importing the Scheduler or sharing its database."""

import msvcrt
import os
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event, RLock, Thread
from typing import Self
from uuid import uuid4

from seedrail_contracts.worker_dispatch import (
    DispatchRequest,
    ExecutionReport,
    StopReason,
    WorkerHealth,
)

from .execution_store import (
    AdmissionClosed,
    check_admission,
    find_record,
    finish_report,
    open_store,
    prepare_store,
    read_report,
    save_report,
    set_admission,
    write_store,
)
from .wrapper_pool import WrapperPool, reserve_ticket


class LocalWorker:
    """Serialize admission while each Wrapper runs in a separate process."""

    def __init__(
        self,
        root: Path,
        name: str,
        capacity: int,
        *,
        logs: Path | None = None,
        monitor: Callable[[WorkerHealth], None] | None = None,
        interval: float = 5,
    ) -> None:
        """Open an exclusive Worker directory and start health reporting.

        :param root: Private persistent location.
        :param name: Stable routing name.
        :param capacity: Maximum simultaneous reservations.
        :param logs: Optional separate storage for raw logs.
        :param monitor: Receiver for changes and periodic snapshots.
        :param interval: Seconds between full reports.
        :returns: None.
        :raises ValueError: Identity, capacity or reporting interval is invalid.
        :raises OSError: Another Worker owns the directory or it is inaccessible.
        :raises sqlite3.Error: The journal could not be initialized.
        """
        if not name.strip() or type(capacity) is not int or capacity < 1 or interval <= 0:
            raise ValueError(
                f"Check Worker name {name!r}, capacity {capacity} and reporting interval {interval}."
            )
        self.root = root.resolve()
        self.logs = (logs or root / "logs").resolve()
        self.name = name
        self.capacity = capacity
        self.generation = uuid4().hex
        self.monitor = monitor
        self.interval = interval
        self.sequence = 0
        self.storage_fault = ""
        self.monitor_error = ""
        self.occupied = 0
        self.lock = RLock()
        self.closed = Event()
        self.pool = WrapperPool(self.root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.owner = (self.root / "worker.lock").open("a+b")
        try:
            self.owner.seek(0)
            msvcrt.locking(self.owner.fileno(), msvcrt.LK_NBLCK, 1)
            prepare_store(self.root, name)
            self.pool.reconcile_jobs()
            self.publisher = Thread(target=self.publish_health, daemon=True)
            self.publisher.start()
        except BaseException:
            self.owner.close()
            raise

    def __enter__(self) -> Self:
        """Return this live host.

        :returns: Worker with active ownership.
        """
        return self

    def __exit__(self, *exc: object) -> None:
        """Stop only this host's remaining processes and release ownership.

        :param exc: Context manager exception details.
        :returns: None.
        """
        with self.lock:
            self.closed.set()
            self.pool.close_jobs()
            self.owner.close()
        self.publisher.join(timeout=0.5)

    def check_owner(self) -> None:
        """Reject operations after the directory lock has been released.

        :returns: None.
        :raises RuntimeError: The Worker has shut down.
        """
        if self.closed.is_set():
            raise RuntimeError(f"Worker {self.name} has closed its journal at {self.root}.")

    def submit_request(self, request: DispatchRequest) -> ExecutionReport:
        """Return existing evidence or start exactly one Wrapper for this execution.

        :param request: Version-bound immutable dispatch.
        :returns: Reservation or prior report.
        :raises ValueError: Conflicting payload or wrong destination.
        :raises RuntimeError: Closed, conflicting or out of capacity.
        :raises AdmissionClosed: Storage cannot accept new work.
        :raises sqlite3.Error: Admission could not be committed.
        """
        with self.lock:
            self.check_owner()
            if request.worker != self.name:
                raise ValueError(
                    f"Execution {request.execution_id} targets {request.worker}, not {self.name}."
                )
            health = self.read_health()
            with write_store(self.root) as db:
                if known := find_record(db, request):
                    return known
                fault = db.execute("SELECT fault FROM worker").fetchone()[0] or check_admission(
                    self.root
                )
                if fault or health.reason:
                    raise AdmissionClosed(
                        f"Worker {self.name} stopped admission. {fault or health.reason}"
                    )
                if not health.available:
                    raise RuntimeError(f"All slots on Worker {self.name} are occupied.")
                sql = "SELECT request FROM executions WHERE source=? AND done=0"
                for row in db.execute(sql, (request.source,)):
                    active = DispatchRequest.model_validate_json(row[0])
                    if active.key == request.key:
                        raise RuntimeError(
                            f"Execution {active.execution_id} still owns {request.key}. Confirm its end before dispatching {request.execution_id}."
                        )
                report = reserve_ticket(db, request, self.logs)
            try:
                self.pool.launch_wrapper(report)
            except OSError as error:
                report = finish_report(
                    report,
                    "launch",
                    f"Cannot start Wrapper {report.ticket}. OS error {error.errno}.",
                )
                with write_store(self.root) as db:
                    save_report(db, report)
            return report

    def request_stop(
        self, request: DispatchRequest, reason: StopReason = "cancel"
    ) -> ExecutionReport:
        """Bind a stop to this attempt, including stops arriving before dispatch.

        :param request: Frozen target of the Scheduler decision.
        :param reason: User cancellation or revision change.
        :returns: Latest facts, pending until the Wrapper confirms the stop.
        :raises ValueError: Conflicting request, reason or Worker.
        :raises RuntimeError: Worker is closed.
        :raises sqlite3.Error: The stop could not be recorded.
        """
        with self.lock:
            self.check_owner()
            if request.worker != self.name or reason not in ("cancel", "supersede", "interrupt"):
                raise ValueError(
                    f"Check Worker {request.worker} and stop reason {reason} for execution {request.execution_id}."
                )
            with write_store(self.root) as db:
                if report := find_record(db, request):
                    db.execute(
                        "UPDATE executions SET stop=? WHERE ticket=? AND stop IS NULL AND done=0",
                        (reason, report.ticket),
                    )
                else:
                    report = finish_report(reserve_ticket(db, request, self.logs), reason)
                    save_report(db, report)
                return report

    def query_execution(self, source: str, execution_id: int) -> ExecutionReport | None:
        """Look up an execution without resubmitting it.

        :param source: Original Scheduler database identity.
        :param execution_id: Attempt ID within that database.
        :returns: Latest progress, or None for an unseen dispatch.
        :raises RuntimeError: Worker is closed.
        :raises sqlite3.Error: The journal could not be read.
        :raises OSError: Process state cannot be verified.
        """
        with self.lock:
            self.check_owner()
            self.pool.reconcile_jobs()
            with closing(open_store(self.root)) as db:
                row = db.execute(
                    "SELECT * FROM executions WHERE source=? AND eid=?", (source, execution_id)
                ).fetchone()
                return read_report(row) if row else None

    def read_health(self) -> WorkerHealth:
        """Sample occupancy independently from admission and connectivity.

        :returns: Timestamped snapshot, including any latched failure.
        :raises RuntimeError: Worker is closed.
        """
        with self.lock:
            self.check_owner()
            self.sequence += 1
            fault = ""
            since = None
            try:
                self.pool.reconcile_jobs()
                with closing(open_store(self.root)) as db:
                    self.occupied = db.execute(
                        "SELECT count(*) FROM executions WHERE done=0"
                    ).fetchone()[0]
                    fault, since = db.execute("SELECT fault,since_at FROM worker").fetchone()
                    fault = fault or check_admission(self.root)
            except (OSError, sqlite3.Error) as error:
                self.storage_fault = (
                    f"Cannot verify Worker storage or processes at {self.root}. {error}"
                )
            reason = self.storage_fault or fault
            return WorkerHealth(
                worker=self.name,
                generation=self.generation,
                sequence=self.sequence,
                observed_at=datetime.now(UTC),
                capacity=self.capacity,
                occupied=self.occupied,
                available=0 if reason else max(0, self.capacity - self.occupied),
                reason=reason,
                blocked_at=since,
            )

    def refresh_status(self) -> WorkerHealth:
        """Verify both storage locations after an operator requests recovery.

        :returns: Current admission status after the manual attempt.
        :raises RuntimeError: Worker is closed.
        """
        with self.lock:
            self.check_owner()
            try:
                self.logs.mkdir(parents=True, exist_ok=True)
                with NamedTemporaryFile(dir=self.logs) as probe:
                    probe.write(b"SeedRail")
                    probe.flush()
                    os.fsync(probe.fileno())
                with write_store(self.root) as db:
                    db.execute("UPDATE worker SET fault='',since_at=NULL")
                set_admission(self.root, True)
                self.storage_fault = ""
            except (OSError, sqlite3.Error) as error:
                self.storage_fault = f"Worker {self.name} cannot resume. Check storage. {error}"
            return self.read_health()

    def publish_health(self) -> None:
        """Deliver changes and periodic samples outside the admission lock.

        :returns: None when the host shuts down. A receiver failure is retried later.
        """
        last = None
        due = 0.0
        while not self.closed.wait(min(0.05, self.interval)):
            with self.lock:
                health = self.read_health() if not self.closed.is_set() else None
            if health is None:
                return
            state = (health.occupied, health.reason)
            if self.monitor and (last != state or time.monotonic() >= due):
                last = state
                due = time.monotonic() + self.interval
                try:
                    self.monitor(health)
                    self.monitor_error = ""
                except Exception as error:
                    self.monitor_error = f"Monitor did not accept report {health.sequence}. {error}"
