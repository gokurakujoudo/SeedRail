"""Launch isolated service processes and wait for observable progress."""

import subprocess
import sys
import time
from pathlib import Path

import httpx

BOOT = """import sys
sys.path.insert(0,sys.argv.pop(1))
from importlib import import_module
raise SystemExit(import_module(sys.argv.pop(1)).run_command())"""


def start_host(stack, folder, module):
    """Launch the package CLI using only the disposable module path.

    :param stack: Service shutdown scope.
    :param folder: Private inputs and runtime files.
    :param module: Dotted service entry module.
    :returns: Owned child process.
    """
    child = subprocess.Popen(
        [
            sys.executable,
            "-IB",
            "-c",
            BOOT,
            str(Path("src").absolute()),
            module,
            "serve",
            "-o",
            "config",
            module + ".json",
        ],
        cwd=folder,
    )
    stack.callback(child.wait, 10)
    stack.callback(child.kill)
    return child


def await_condition(probe):
    """Wait for a service operation while tolerating restarts.

    :param probe: Read-only condition.
    :returns: First matching observation.
    :raises AssertionError: Progress failed within the local test bound.
    """
    end = time.monotonic() + 35
    while time.monotonic() < end:
        try:
            if result := probe():
                return result
        except httpx.TransportError:
            pass
        time.sleep(0.1)
    raise AssertionError(f"Service did not reach {probe!r}.")
