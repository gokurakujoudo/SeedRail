"""Reconcile a killed pricing worker without restarting the publisher."""

import os
import socket
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path

from seedrail_worker.local_worker import LocalWorker
from seedrail_worker.windows_jobs import check_empty
from worker_examples import build_request, open_feed, quote_program, read_order, wait_until

WORKER = """
import os, sys, threading
watchdog = threading.Timer(35, os._exit, args=(80,))
watchdog.daemon = True
watchdog.start()
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from seedrail_worker.local_worker import LocalWorker
from seedrail_contracts.worker_dispatch import DispatchRequest
with LocalWorker(Path.cwd(), "pricing", 1) as worker:
    worker.submit_request(DispatchRequest.model_validate_json(Path("input.json").read_bytes()))
    if sys.stdin.buffer.read(1) == b"x":
        # The interpreter owns the lock. Killing the venv launcher alone can leave it alive.
        os._exit(79)
"""


def test_worker_crash(tmp_path: Path) -> None:
    """Crash the lock owner with a separate guard against a stuck child interpreter.

    :param tmp_path: Private Worker directory under the test workspace.
    :returns: None.
    :raises AssertionError: The real host did not crash or recovery lost the original result.
    :raises subprocess.TimeoutExpired: The failed Worker did not release its process.
    """
    with ExitStack() as stack:
        listener = stack.enter_context(socket.socket())
        request = build_request(quote_program(listener), cwd=str(tmp_path))
        (tmp_path / "input.json").write_text(request.model_dump_json(), encoding="utf8")
        child = stack.enter_context(
            subprocess.Popen(
                [sys.executable, "-IB", "-c", WORKER, os.path.abspath("src")],
                cwd=tmp_path,
                stdin=subprocess.PIPE,
            )
        )
        try:
            stack.enter_context(open_feed(listener))
            original = read_order(tmp_path)
            assert original.started_at and original.reason is None
            outer = "worker-" + original.ticket
            inner = "business-" + original.ticket
            assert not check_empty(outer) and not check_empty(inner)
        finally:
            child.communicate(b"x", timeout=20)
            assert child.returncode == 79
        # Keep the feed open so closing the test socket cannot make the writer exit.
        wait_until(lambda: check_empty(outer) and check_empty(inner))
        assert (tmp_path / "quotes").read_bytes() == b"q"
    with LocalWorker(tmp_path, "pricing", 1) as worker:
        report = worker.submit_request(request)
        assert report.ticket == original.ticket and report.started_at == original.started_at
        assert report.reason == "lost" and report.finished_at
        assert (tmp_path / "quotes").read_bytes() == b"q"
        assert worker.read_health().occupied == 0
