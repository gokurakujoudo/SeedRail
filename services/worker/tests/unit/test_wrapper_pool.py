"""Exercise interrupted launches and uncertain stop confirmation."""

import os
import sys
from unittest.mock import Mock

from seedrail_worker.execution_store import prepare_store, read_report, write_store
from seedrail_worker.windows_jobs import ProcessJob
from seedrail_worker.wrapper_pool import WrapperPool, reserve_ticket
from worker_examples import build_request, wait_until


def test_late_cleanup(tmp_path):
    """Preserve a reservation until the outer job is observably empty.

    :param tmp_path: Local Worker state.
    :returns: None.
    """
    prepare_store(tmp_path, "pricing")
    pool = WrapperPool(tmp_path)
    with write_store(tmp_path) as db:
        report = reserve_ticket(db, build_request(), tmp_path)
    job = ProcessJob("worker-" + report.ticket)
    try:
        child = job.start_process(
            (sys.executable, "-c", "import time;time.sleep(15)"), tmp_path, dict(os.environ)
        )
        try:
            pool.reconcile_jobs()
            with write_store(tmp_path) as db:
                assert read_report(db.execute("SELECT * FROM executions").fetchone()).reason is None
            dead = Mock()
            dead.read_exit.return_value = 1
            pool.live[report.ticket] = (job, dead)
            pool.reconcile_jobs()
            assert report.ticket in pool.live
            wait_until(lambda: child.read_exit() is not None)
            wait_until(lambda: not job.count_processes())
            pool.reconcile_jobs()
            assert not pool.live
            with write_store(tmp_path) as db:
                assert (
                    read_report(db.execute("SELECT * FROM executions").fetchone()).reason == "lost"
                )
        finally:
            child.close_handle()
    finally:
        pool.close_jobs()
