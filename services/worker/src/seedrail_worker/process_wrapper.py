"""Supervise a single business process tree and commit its evidence."""

import os
import sqlite3
import time
from contextlib import ExitStack, closing, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from seedrail_contracts.worker_dispatch import (
    DispatchRequest,
    ExecutionReport,
    FinishReason,
    StopReason,
)

from .execution_store import (
    finish_report,
    open_store,
    read_report,
    record_fault,
    save_report,
    set_admission,
    write_store,
)
from .output_streams import OutputStreams
from .windows_jobs import ProcessInfo, ProcessJob


def read_stop(db: sqlite3.Connection, ticket: str) -> StopReason | None:
    """Read the first stop instruction bound to this ticket.

    :param db: Local journal.
    :param ticket: Unique execution reservation.
    :returns: Stop reason, or None if still eligible.
    :raises sqlite3.Error: The journal cannot be read.
    """
    return cast(
        StopReason | None,
        db.execute("SELECT stop FROM executions WHERE ticket=?", (ticket,)).fetchone()[0],
    )


def watch_tree(
    root: Path,
    job: ProcessJob,
    main: ProcessInfo,
    report: ExecutionReport,
    logs: OutputStreams,
    start: float,
    limit: float | None,
) -> ExecutionReport:
    """Wait for all descendants, retaining the natural main status separately.

    :param root: Worker data directory.
    :param job: Wrapper-owned inner job.
    :param main: Business command handle.
    :param report: Committed start evidence.
    :param logs: Active stream readers.
    :param start: Monotonic origin for the whole tree.
    :param limit: Allowed seconds or None for unlimited.
    :returns: Tree completion before final pipe cleanup.
    :raises OSError: Process accounting or termination failed.
    :raises sqlite3.Error: Control evidence could not be read or saved.
    """
    reason: FinishReason = "exit"
    with closing(open_store(root)) as db:
        while True:
            stop = read_stop(db, report.ticket)
            active = job.count_processes()
            elapsed = time.monotonic() - start
            now = datetime.now(UTC)
            code = main.read_exit()
            if report.main_exit_at is None and code is not None and reason == "exit":
                report = report.model_copy(update=dict(exit_code=code, main_exit_at=now))
                with db:
                    save_report(db, report)
            expired = limit is not None and elapsed > limit
            if not active and code is not None:
                if expired and reason == "exit":
                    reason = "timeout"
                return report.model_copy(
                    update=dict(finished_at=now, elapsed=elapsed, reason=reason)
                )
            if reason == "exit" and (stop or expired or logs.errors):
                if job.count_processes():
                    reason = "logs" if logs.errors else "timeout" if expired else stop or "cancel"
                    job.stop_processes()
                    if logs.errors:
                        with suppress(OSError):
                            set_admission(root, False)
                        with write_store(root) as writer:
                            record_fault(writer, logs.errors[0])
            time.sleep(0.01)


def run_tree(root: Path, row: sqlite3.Row, logs: OutputStreams) -> ExecutionReport:
    """Commit the launch under the same lock as cancellation.

    :param root: Worker journal location.
    :param row: Claimed command and paths.
    :param logs: Capture destination.
    :returns: End evidence after readers have closed.
    :raises OSError: Creating the logs or controlling the job failed.
    :raises sqlite3.Error: The journal is unavailable.
    """
    request = DispatchRequest.model_validate_json(row["request"])
    report = read_report(row)
    env = dict(os.environ)
    env.update({name.upper(): value for name, value in request.env})
    with ExitStack() as resources:
        with ExitStack() as writers:
            try:
                handles = writers.enter_context(logs.open_handles(resources))
            except OSError as error:
                logs.errors.append(
                    f"Cannot open streams for {logs.directory}. OS error {error.errno}."
                )
                return report
            with write_store(root) as db:
                if stop := read_stop(db, report.ticket):
                    return finish_report(report, stop)
                now = datetime.now(UTC)
                if not request.manual and request.deadline and now > request.deadline:
                    return finish_report(report, "expired")
                job = ProcessJob("business-" + report.ticket)
                resources.callback(job.close_handle)
                start = time.monotonic()
                try:
                    main = job.start_process(request.argv, Path(row["cwd"]), env, handles)
                except OSError as error:
                    return finish_report(
                        report,
                        "launch",
                        f"Cannot launch execution {report.execution_id} in {row['cwd']}. Windows error {error.winerror}.",
                    )
                resources.callback(main.close_handle)
                report = report.model_copy(update=dict(started_at=now, pid=main.pid))
                save_report(db, report)
        limit = request.timeout.total_seconds() if request.timeout else None
        return watch_tree(root, job, main, report, logs, start, limit)


def run_wrapper(root: Path, ticket: str) -> None:
    """Claim a durable dispatch exactly once and commit its terminal evidence.

    :param root: Worker journal directory.
    :param ticket: Local command token supplied by the owning Worker.
    :returns: None.
    :raises OSError: Process ownership or termination needs reconciliation.
    :raises ValueError: The launch ticket is unknown or already used.
    :raises sqlite3.Error: Durable ownership or completion could not be recorded.
    """
    with write_store(root) as db:
        row = db.execute(
            "UPDATE executions SET claimed=1 WHERE ticket=? AND claimed=0 AND done=0 RETURNING *",
            (ticket,),
        ).fetchone()
        if row is None:
            raise ValueError(
                f"Cannot claim ticket {ticket}. Check the Worker directory and previous claims."
            )
    logs = OutputStreams(Path(row["logs"]) / ticket)
    result = run_tree(root, row, logs)
    with write_store(root) as db:
        if logs.errors:
            with suppress(OSError):
                set_admission(root, False)
            result = finish_report(result, "logs", logs.errors[0])
            record_fault(db, result.detail)
        save_report(db, result)
