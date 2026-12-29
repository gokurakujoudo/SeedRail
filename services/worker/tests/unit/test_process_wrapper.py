"""Exercise the Wrapper directly with private journals and real native commands."""

import socket
import time
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from itertools import chain, repeat
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace

import pytest
from seedrail_worker.execution_store import write_store
from seedrail_worker.process_wrapper import run_wrapper
from seedrail_worker.windows_jobs import check_empty
from worker_examples import (
    build_request,
    open_feed,
    quote_program,
    read_order,
    save_order,
    wait_until,
)


@pytest.mark.parametrize(
    "case", ["expired", "manual", "cancel", "supersede", "launch", "timeout", "logs"]
)
def test_command_bounds(tmp_path: Path, case: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """A manual override affects the launch window only.

    :param tmp_path: Private journal and outputs.
    :param case: Time, stop, storage or launch boundary.
    :param monkeypatch: Advance the Wrapper clock independently of the child process.
    :returns: None.
    """
    if case in ("manual", "timeout"):
        # The Wrapper samples its start before CreateProcess, then checks the running tree.
        ticks = chain([0.0], repeat(0.121))
        clock = SimpleNamespace(monotonic=ticks.__next__, sleep=time.sleep)
        monkeypatch.setattr("seedrail_worker.process_wrapper.time", clock)
    past = datetime.now(UTC) - timedelta(seconds=1)
    command = build_request(
        "import time;time.sleep(5)",
        deadline=past if case in ("expired", "manual") else None,
        manual=case == "manual",
        timeout=timedelta(seconds=0.12),
    )
    if case == "launch":
        command = build_request(argv=("missing-market-feed.exe",))
    if case == "logs":
        (tmp_path / "logs").touch()
    ticket = save_order(tmp_path, command, case if case in ("cancel", "supersede") else None)
    run_wrapper(tmp_path, ticket)
    report = read_order(tmp_path)
    assert report.reason == ("timeout" if case == "manual" else case)
    assert bool(report.started_at) == (case in ("timeout", "manual"))
    assert report.finished_at and report.exit_code is None
    if report.started_at:
        assert report.elapsed == 0.121 and check_empty("business-" + ticket)
    with pytest.raises(ValueError, match="claim"):
        run_wrapper(tmp_path, ticket)


@pytest.mark.parametrize("action", ["cancel", "timeout", "exit"])
def test_descendant_controls(tmp_path: Path, action: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Use the parent exit code only after the final writer exits.

    :param tmp_path: Private Wrapper data.
    :param action: What happens after the parent returns.
    :param monkeypatch: Advance only the Wrapper's timeout clock after the parent exits.
    :returns: None.
    """
    expired = Event()
    if action == "timeout":
        # Keep the real child alive while a loaded Windows host starts the parent.
        clock = SimpleNamespace(
            monotonic=lambda: 2.0 if expired.is_set() else 0.0, sleep=time.sleep
        )
        monkeypatch.setattr("seedrail_worker.process_wrapper.time", clock)
    with ExitStack() as stack:
        listener = stack.enter_context(socket.socket())
        child = quote_program(listener)
        code = f"""import subprocess, sys
subprocess.Popen([sys.executable, "-IB", "-c", {child!r}])
sys.exit(7)
"""
        request = build_request(
            code, cwd=str(tmp_path), timeout=timedelta(seconds=1.2) if action == "timeout" else None
        )
        ticket = save_order(tmp_path, request)
        thread = Thread(target=run_wrapper, args=(tmp_path, ticket))
        thread.start()
        try:
            feed = stack.enter_context(open_feed(listener))
            wait_until(lambda: read_order(tmp_path).exit_code == 7)
            assert read_order(tmp_path).reason is None and not check_empty("business-" + ticket)
            if action == "cancel":
                with write_store(tmp_path) as db:
                    db.execute("UPDATE executions SET stop='cancel'")
            elif action == "exit":
                feed.sendall(b"x")
                assert feed.recv(1) == b"x"
                feed.shutdown(socket.SHUT_WR)
        finally:
            expired.set()
            thread.join(10)
        assert not thread.is_alive() and check_empty("business-" + ticket)
    assert (tmp_path / "quotes").read_bytes() == (b"qx" if action == "exit" else b"q")
    result = read_order(tmp_path)
    assert result.reason == action and result.exit_code == 7
    assert result.main_exit_at < result.finished_at


def test_unconfirmed_tree(tmp_path, monkeypatch):
    """An accounting error leaves the outcome pending for the outer owner.

    :param tmp_path: Journal for a real managed command.
    :param monkeypatch: Interrupt the accounting query after launch.
    :returns: None.
    """
    from unittest.mock import Mock

    from seedrail_worker.windows_jobs import ProcessJob

    ticket = save_order(tmp_path, build_request("import time;time.sleep(20)"))
    monkeypatch.setattr(
        ProcessJob, "count_processes", Mock(side_effect=OSError("accounting interrupted"))
    )
    with pytest.raises(OSError, match="accounting interrupted"):
        run_wrapper(tmp_path, ticket)
    assert read_order(tmp_path).started_at
    assert not read_order(tmp_path).reason
    wait_until(lambda: check_empty("business-" + ticket))
