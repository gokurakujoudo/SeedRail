"""Exercise independent pricing and reconciliation slots under a Wrapper crash."""

import os
import signal

import pytest
from seedrail_contracts.task_definitions import InstanceKey
from seedrail_worker.local_worker import LocalWorker
from worker_examples import build_request, wait_until


def test_exchange_session(tmp_path):
    """Keep reconciliation running when the pricing Wrapper dies.

    :param tmp_path: Private Worker and command data.
    :returns: None.
    """
    quote = build_request("import time;time.sleep(30)")
    reconcile = build_request(
        "import time;time.sleep(30)",
        execution_id=2,
        key=InstanceKey("reconcile", quote.key.as_of_date),
    )
    revision = build_request(execution_id=3, version=1)
    with LocalWorker(tmp_path, "pricing", 2) as host:
        receipt = host.submit_request(quote)
        with pytest.raises(RuntimeError, match="still owns"):
            host.submit_request(revision)
        host.submit_request(reconcile)
        wait_until(lambda: host.query_execution("daily", 2).started_at)
        wait_until(lambda: host.query_execution("daily", 1).started_at)
        assert host.read_health().occupied == 2
        job, wrapper = host.pool.live[receipt.ticket]
        os.kill(wrapper.pid, signal.SIGTERM)
        wait_until(lambda: host.query_execution("daily", 1).reason == "lost")
        assert host.read_health().available == 1
        assert host.query_execution("daily", 2).reason is None
        host.submit_request(revision)
        wait_until(lambda: host.query_execution("daily", 3).reason == "exit")
        assert host.request_stop(quote).reason == "lost"
        host.request_stop(reconcile, "supersede")
        wait_until(lambda: host.query_execution("daily", 2).reason == "supersede")
        assert host.read_health().available == 2
