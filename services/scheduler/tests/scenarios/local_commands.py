"""Run real deployment commands while isolating launches in a Windows Job."""

import msvcrt
import os
import runpy
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest


def verify_refusal(root, action, arguments):
    """Exercise the CLI against live files and hosts without allowing a new process.

    :param root: Private deployment whose owners or settings should fail validation.
    :param action: Start or stop command.
    :param arguments: Additional CLI tokens including any maintenance guard.
    :returns: None after observing an explicit nonzero exit and no launch attempt.
    :raises AssertionError: The command passed or tried to spawn a child.
    :raises OSError: The local command script could not be read.
    """
    script = str(Path("tools/local_services.py").absolute())
    argv = [script, action, "-o", "root", str(root), *arguments]
    with patch.object(sys, "argv", argv), patch.object(sys, "path", sys.path.copy()):
        with patch.object(
            subprocess, "Popen", side_effect=AssertionError("Unexpected launch.")
        ) as spawn:
            with pytest.raises(SystemExit) as exit_info:
                runpy.run_path(script, run_name="__main__")
            spawn.assert_not_called()
    assert isinstance(exit_info.value.code, int) and exit_info.value.code != 0


BOOT = """
import runpy,sys
sys.path.insert(0,sys.argv.pop(1))
script=sys.argv.pop(1)
sys.argv[0]=script
runpy.run_path(script,run_name="__main__")
"""


def invoke_local(job, root, action, *arguments, success=True):
    """Invoke the installed command framework against one isolated deployment.

    :param job: Windows Job containing only the test-owned process tree.
    :param root: Service configuration and ownership directory.
    :param action: Requested lifecycle operation.
    :param arguments: Guard or preview arguments.
    :param success: Expected exit status.
    :returns: None.
    """
    if not success:
        verify_refusal(root, action, arguments)
        return
    out, err = root / "command.out", root / "command.err"
    with open(os.devnull, "rb") as source, out.open("wb") as stdout, err.open("wb") as stderr:
        handles = tuple(msvcrt.get_osfhandle(f.fileno()) for f in (source, stdout, stderr))
        for handle in handles:
            os.set_handle_inheritable(handle, True)
        process = job.start_process(
            (
                sys.executable,
                "-IB",
                "-c",
                BOOT,
                str(Path("src").absolute()),
                str(Path("tools/local_services.py").absolute()),
                action,
                "-o",
                "root",
                str(root),
                *arguments,
            ),
            Path.cwd(),
            dict(os.environ),
            handles,
        )
    try:
        deadline = time.monotonic() + 180
        while (code := process.read_exit()) is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert code == 0, (
            action,
            code,
            out.read_bytes(),
            err.read_bytes(),
        )
    finally:
        process.close_handle()
