"""Reconcile a killed pricing worker without restarting the publisher."""

import os
import subprocess
import sys
import time

from seedrail_worker.local_worker import LocalWorker
from worker_examples import build_request, wait_until


def test_worker_crash(tmp_path):
    """Crash the lock-owning interpreter while the quote writer is still producing updates.

    :param tmp_path: Private Worker directory under the test workspace.
    :returns: None.
    :raises AssertionError: The real host did not crash or recovery lost the original result.
    :raises subprocess.TimeoutExpired: The failed Worker did not release its process.
    """
    marker = tmp_path / "quotes"
    request = build_request(
        "import time; f=open('quotes','ab',0)\nwhile True: f.write(b'q'); time.sleep(.01)",
        cwd=str(tmp_path),
    )
    (tmp_path / "input.json").write_text(request.model_dump_json())
    code = """
import os,sys,time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from seedrail_worker.local_worker import LocalWorker
from seedrail_contracts.worker_dispatch import DispatchRequest
with LocalWorker(Path.cwd(), 'pricing', 1) as worker:
    worker.submit_request(DispatchRequest.model_validate_json(Path('input.json').read_bytes()))
    deadline = time.monotonic() + 60
    while not Path("crash-now").exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    # Exit without running LocalWorker.__exit__ in the process that actually owns the lock.
    os._exit(79)
"""
    with subprocess.Popen(
        [sys.executable, "-IB", "-c", code, str(os.path.abspath("src"))], cwd=tmp_path
    ) as child:
        try:
            wait_until(marker.exists)
        finally:
            # Killing the Windows venv redirector alone can leave its interpreter alive.
            (tmp_path / "crash-now").touch()
            assert child.wait(timeout=20) == 79
    with LocalWorker(tmp_path, "pricing", 1) as worker:
        report = worker.submit_request(request)
        assert report.reason == "lost" and report.started_at
        before = marker.stat().st_size
        time.sleep(0.12)
        assert marker.stat().st_size == before > 0
        assert worker.read_health().occupied == 0
