"""Collect Windows host observations and compact, anonymous timing distributions."""

import ctypes
import json
import math
import os
import platform
import re
import shutil
import sqlite3
import statistics
import subprocess
import sys
import winreg
from pathlib import Path
from time import perf_counter, sleep

from seedrail_contracts.rpc_messages import WorkerPulse


def sample_resources() -> tuple[float, float, float]:
    """Enforce free-space and physical memory limits on every injection.

    :returns: Available and installed physical memory and free disk space in GiB.
    :raises OSError: Windows memory counters are unavailable.
    :raises RuntimeError: The system or test volume is below the safety margin.
    """
    status = (ctypes.c_ulonglong * 8)(64)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(status):
        raise OSError("Cannot sample physical memory with GlobalMemoryStatusEx.")
    free, total = status[2] / 2**30, status[1] / 2**30
    volumes = (Path.cwd(), Path(os.environ["SystemRoot"]))
    disk = min(shutil.disk_usage(volume).free for volume in volumes) / 2**30
    if free < 2 or disk < 10:
        raise RuntimeError(f"Stopped load with {free:.2f} GiB RAM and {disk:.2f} GiB disk free.")
    return free, total, disk


def print_environment() -> None:
    """Record the platform without machine names, users or business directories.

    :returns: None. Prints the release, hardware, power plan and free resources.
    """
    with winreg.OpenKey(
        winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
    ) as key:
        cpu = winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
    power = re.search(
        rb"[0-9a-fA-F-]{36}", subprocess.check_output(["powercfg", "/getactivescheme"])
    )
    busy, total = read_processor()
    sleep(1)
    end_busy, end_total = read_processor()
    load = 100 * (end_busy - busy) / (end_total - total)
    print(
        f"\nWindows {platform.version()} | {cpu} x{os.cpu_count()} logical | "
        f"{power.group().decode() if power else 'unknown plan'} | CPU before trial {load:.1f}% | "
        f"Python {sys.version_info[:3]} | SQLite {sqlite3.sqlite_version} | "
        f"SeedRail {WorkerPulse.model_fields['release'].default} | RAM free,total and disk free "
        f"(GiB) {tuple(round(v, 2) for v in sample_resources())}",
        flush=True,
    )


def elapsed_ms(start: float) -> float:
    """Read elapsed wall time without relying on changes to the system clock.

    :param start: Monotonic time in seconds.
    :returns: Elapsed milliseconds.
    """
    return (perf_counter() - start) * 1000


def print_results(label: str, **metrics: list[float] | int | float | str) -> None:
    """Summarize complete distributions with counts and nearest-rank tail percentiles.

    :param label: Test group and independent variable.
    :param metrics: Scalar measurements or nonempty sample lists.
    :returns: None. Prints only aggregate, nonidentifying observations.
    """
    summary = {}
    for key, values in metrics.items():
        if isinstance(values, list):
            samples = sorted(values)
            n = len(samples)
            points = [
                statistics.median(samples),
                *(samples[math.ceil(p * n) - 1] for p in (0.95, 0.99, 1)),
            ]
            summary[key] = [n, *(round(point, 3) for point in points)]
        else:
            summary[key] = round(values, 3) if isinstance(values, float) else values
    print(label, json.dumps(summary, separators=(",", ":")), flush=True)


def read_processor() -> tuple[int, int]:
    """Sample cumulative CPU time across Windows logical processors.

    :returns: Busy and total CPU time in 100 ns intervals.
    :raises OSError: Windows could not read the counters.
    """
    idle, kernel, user = (ctypes.c_ulonglong() for _ in range(3))
    if not ctypes.windll.kernel32.GetSystemTimes(
        ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
    ):
        raise OSError("Cannot sample host CPU load with GetSystemTimes.")
    total = kernel.value + user.value
    return total - idle.value, total
