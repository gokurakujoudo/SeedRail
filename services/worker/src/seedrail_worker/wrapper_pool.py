"""Own one outer Windows job per occupied Worker slot."""

import os
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from seedrail_contracts.worker_dispatch import DispatchRequest, ExecutionReport

from .execution_store import finish_report, read_report, save_report, write_store
from .windows_jobs import ProcessInfo, ProcessJob, check_empty

BOOTSTRAP = """import sys
sys.path.insert(0,sys.argv.pop(1))
from seedrail_worker.worker_commands import run_command
raise SystemExit(run_command())
"""


def reserve_ticket(db: sqlite3.Connection, request: DispatchRequest, logs: Path) -> ExecutionReport:
    """Persist the command before launching a Wrapper.

    :param db: Admission transaction.
    :param request: Dispatch already checked for conflicts.
    :param logs: Destination root for stream files.
    :returns: Initial reservation.
    :raises sqlite3.Error: The execution cannot be committed.
    """
    ticket = "t" + uuid4().hex
    report = ExecutionReport(
        source=request.source,
        execution_id=request.execution_id,
        ticket=ticket,
        accepted_at=datetime.now(UTC),
    )
    db.execute(
        """INSERT INTO executions(source,eid,ticket,request,report,cwd,logs)
                VALUES(?,?,?,?,?,?,?)""",
        (
            request.source,
            request.execution_id,
            ticket,
            request.model_dump_json(),
            report.model_dump_json(),
            str(Path(request.cwd or ".").absolute()),
            str(logs),
        ),
    )
    return report


class WrapperPool:
    """Retain only Worker-owned handles, never reopen a process by PID."""

    def __init__(self, root: Path) -> None:
        """Start an empty pool before reconciling a previous owner.

        :param root: Locked Worker directory.
        :returns: None.
        """
        self.root = root
        self.live: dict[str, tuple[ProcessJob, ProcessInfo]] = {}

    def launch_wrapper(self, report: ExecutionReport) -> None:
        """Start a private CLI process in the reservation directory.

        :param report: Committed reservation.
        :returns: None.
        :raises OSError: Windows could not create the isolated process.
        """
        job = ProcessJob("worker-" + report.ticket)
        try:
            argv = (
                sys.executable,
                "-IB",
                "-c",
                BOOTSTRAP,
                str(Path(__file__).resolve().parents[1]),
                "wrap",
                "-o",
                "ticket",
                report.ticket,
            )
            process = job.start_process(argv, self.root, dict(os.environ))
        except OSError:
            job.close_handle()
            raise
        self.live[report.ticket] = (job, process)

    def reconcile_jobs(self) -> None:
        """Collect dead Wrappers and confirm abandoned trees before reporting loss.

        :returns: None. A surviving member keeps the reservation outstanding.
        :raises OSError: Windows cannot confirm the state of a job.
        :raises sqlite3.Error: Reconciliation cannot be persisted.
        """
        for ticket, (job, process) in list(self.live.items()):
            if process.read_exit() is not None:
                if job.count_processes():
                    job.stop_processes()
                    continue
                process.close_handle()
                job.close_handle()
                del self.live[ticket]
        with write_store(self.root) as db:
            for row in db.execute("SELECT * FROM executions WHERE done=0").fetchall():
                ticket = row["ticket"]
                if ticket not in self.live and check_empty("worker-" + ticket):
                    save_report(
                        db,
                        finish_report(
                            read_report(row),
                            "lost",
                            f"Worker or Wrapper exited during {ticket}. The process tree has stopped.",
                        ),
                    )

    def close_jobs(self) -> None:
        """Terminate remaining trees on host shutdown.

        :returns: None. Recovery will verify any pending terminations.
        """
        for job, process in self.live.values():
            job.close_handle()
            process.close_handle()
        self.live.clear()
