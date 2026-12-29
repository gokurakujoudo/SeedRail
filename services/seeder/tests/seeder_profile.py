"""Profile actual isolated previews and service launches in selected pytest cases."""

import json
import subprocess
from collections import Counter
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
from threading import Lock
from time import perf_counter_ns
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import service_hosts
from seedrail_management.config import preview_runner
from seedrail_seeder.stage_timings import StageTimings

PROFILE_BOOT = """from time import perf_counter_ns
entered = perf_counter_ns()
import sys
sys.path[:0] = sys.argv[1:]
from seedrail_seeder.snapshot_preview import serve_preview
loaded = perf_counter_ns()
from seedrail_seeder.stage_timings import StageTimings
import json
from pathlib import Path
probe = StageTimings()
with probe.trace_lcl():
    ready = perf_counter_ns()
    try:
        serve_preview()
    finally:
        done = perf_counter_ns()
        try:
            path = Path("stages.tmp")
            with path.open("w", encoding="utf-8") as stream:
                json.dump([entered, loaded, ready, done, probe.elapsed, probe.counts], stream)
            path.replace("stages.json")
        except OSError:
            pass
"""

CASES = {}
ISOLATED = preview_runner.invoke_interpreter


class CaseProfile:
    """Sum individual process intervals, including overlapping children."""

    def __init__(self):
        """Prepare thread-safe counters for a single test.

        :returns: None.
        """
        self.times = Counter()
        self.counts = Counter()
        self.direct = StageTimings()
        self.seen = set()
        self.host_files = []
        self.lock = Lock()

    def run_preview(self, body, packages, folder, *, timeout):
        """Use the original sandbox, JSON pipes, resource limits and error mapping.

        :param body: Unmodified request bytes.
        :param packages: Paths validated by Management.
        :param folder: Disposable working directory.
        :param timeout: Production deadline in seconds.
        :returns: Unmodified process result.
        """
        key = sha256(body).digest()
        with self.lock:
            repeat = key in self.seen
            self.seen.add(key)
        start = perf_counter_ns()
        try:
            return ISOLATED(body, packages, folder, timeout=timeout)
        finally:
            end = perf_counter_ns()
            output = Path(folder) / "stages.json"
            with self.lock:
                self.counts["process"] += 1
                self.times["process"] += end - start
                if repeat:
                    self.counts["same_input"] += 1
                    self.times["same_input"] += end - start
                try:
                    self.add_sample(start, end, json.loads(output.read_text(encoding="utf8")))
                except OSError, ValueError, TypeError, AttributeError:
                    self.counts["missing"] += 1

    def add_sample(self, start, end, sample):
        """Account separately for startup, import, measurement setup and exit.

        :param start: Parent's clock before launching the isolated preview.
        :param end: Parent's clock at the end of the run.
        :param sample: Numeric timings and counts from one child.
        :returns: None.
        """
        entered, loaded, ready, done, elapsed, counts = sample
        if not (
            start <= entered <= loaded <= ready <= done <= end
            and isinstance(elapsed, dict)
            and isinstance(counts, dict)
            and all(
                type(value) is int and value >= 0 for value in (*elapsed.values(), *counts.values())
            )
            and sum(elapsed.values()) <= done - ready
        ):
            self.counts["missing"] += 1
            return
        self.times.update(
            launch=entered - start,
            imports=loaded - entered,
            probe=ready - loaded,
            other=done - ready - sum(elapsed.values()),
            exit=end - done,
        )
        self.times.update(elapsed)
        self.counts.update(counts)

    def start_host(self, command, **options):
        """Record startup of the independent services separately from previews.

        :param command: Unmodified service host command.
        :param options: Local service directory.
        :returns: Real subprocess handle owned by the original service fixture.
        """
        command = list(command)
        index = command.index("-c") + 1
        path = Path(options["cwd"]) / f"host-{len(self.host_files)}.txt"
        command[index] = "from time import perf_counter_ns\nentered=perf_counter_ns()\n" + command[
            index
        ].replace(
            "raise SystemExit(import_module(sys.argv.pop(1)).run_command())",
            "run=import_module(sys.argv.pop(1)).run_command\n"
            f"with open({str(path)!r}, 'w') as out: print(entered,perf_counter_ns(),file=out)\n"
            "raise SystemExit(run())",
        )
        self.host_files.append((path, perf_counter_ns()))
        return subprocess.Popen(command, **options)

    def finish_case(self):
        """Forget input fingerprints and read startup samples before suite cleanup.

        :returns: None.
        """
        self.seen.clear()
        for path, start in self.host_files:
            self.counts["hosts"] += 1
            try:
                entered, loaded = map(int, path.read_text().split())
            except OSError, ValueError:
                self.counts["missing_host"] += 1
            else:
                self.times["host_launch"] += entered - start
                self.times["host_import"] += loaded - entered
        self.host_files.clear()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item):
    """Instrument just the preview and service launch sites for one test.

    :param item: Pytest case including parameter ID.
    :yields: Control to pytest, including fixture setup and teardown.
    :returns: The original protocol result.
    """
    case = CASES[item.nodeid] = CaseProfile()
    with ExitStack() as scope:
        scope.enter_context(patch.object(preview_runner, "BOOT", PROFILE_BOOT))
        scope.enter_context(patch.object(preview_runner, "invoke_interpreter", case.run_preview))
        scope.enter_context(case.direct.trace_lcl())
        scope.enter_context(
            patch.object(service_hosts, "subprocess", SimpleNamespace(Popen=case.start_host))
        )
        scope.callback(case.finish_case)
        return (yield)


def pytest_terminal_summary(terminalreporter):
    """Print only numeric aggregates by test, without sources or fingerprints.

    :param terminalreporter: Pytest terminal writer.
    :returns: None.
    """
    terminalreporter.write_sep("=", "Seeder stages in ms (summed process time)")
    for name, case in CASES.items():
        times = {key: round(value / 1_000_000, 3) for key, value in case.times.items()}
        direct = {key: round(v / 1_000_000, 3) for key, v in case.direct.elapsed.items()}
        terminalreporter.write_line(
            json.dumps(
                dict(
                    case=name,
                    ms=times,
                    counts=case.counts,
                    local_ms=direct,
                    local_counts=case.direct.counts,
                )
            )
        )
    CASES.clear()
