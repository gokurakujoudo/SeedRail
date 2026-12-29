"""Verify that Windows keeps the full market data tree under one owner."""

import os
import sys
from contextlib import ExitStack

import pytest
from seedrail_worker.windows_jobs import ProcessJob, check_empty
from worker_examples import wait_for_exit, wait_until


def test_job_lifetime(tmp_path):
    """A child can continue after the pricing launcher returns.

    :param tmp_path: Isolated process directory.
    :returns: None.
    """
    code = "import subprocess,sys; subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)']);sys.exit(2)"
    with ExitStack() as stack:
        job = ProcessJob("rail-" + tmp_path.parent.name + str(os.getpid()))
        stack.callback(job.close_handle)
        assert check_empty(job.name) and job.count_processes() == 0
        with ExitStack() as handles:
            command = job.start_process((sys.executable, "-c", code), tmp_path, dict(os.environ))
            handles.callback(command.close_handle)
            assert wait_for_exit(command) == 2
            assert job.count_processes() > 0  # The venv launcher may add another process.
            with pytest.raises(FileExistsError):
                ProcessJob(job.name)
            assert not check_empty(job.name)
            job.stop_processes()
            wait_until(lambda: not job.count_processes())
        with pytest.raises(OSError):
            job.start_process(("no-such-pricer.exe",), tmp_path, dict(os.environ))
    assert check_empty(job.name)
