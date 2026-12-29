"""Exercise the Wrapper directly with private journals and real native commands."""

import time
from datetime import UTC, datetime, timedelta
from threading import Event, Thread
from types import SimpleNamespace

import pytest
from seedrail_worker.execution_store import write_store
from seedrail_worker.process_wrapper import run_wrapper
from worker_examples import build_request, read_order, save_order, wait_until


@pytest.mark.parametrize(
    "case", ["expired", "manual", "cancel", "supersede", "launch", "timeout", "logs"]
)
def test_command_bounds(tmp_path, case):
    """A manual override affects the launch window only.

    :param tmp_path: Private journal and outputs.
    :param case: Time, stop, storage or launch boundary.
    :returns: None.
    """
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
    with pytest.raises(ValueError, match="claim"):
        run_wrapper(tmp_path, ticket)


@pytest.mark.parametrize("action", ["cancel", "timeout", "exit"])
def test_descendant_controls(tmp_path, action, monkeypatch):
    """Use the parent exit code only after the final writer exits.

    :param tmp_path: Private Wrapper data.
    :param action: What happens after the parent returns.
    :param monkeypatch: Advance only the Wrapper's timeout clock after the parent exits.
    :returns: None.
    """
    duration = 0.6 if action == "exit" else 30
    expired = Event()
    if action == "timeout":
        # Keep the real child alive while a loaded Windows host starts the parent.
        clock = SimpleNamespace(
            monotonic=lambda: 2.0 if expired.is_set() else 0.0, sleep=time.sleep
        )
        monkeypatch.setattr("seedrail_worker.process_wrapper.time", clock)
    child = f"import time;time.sleep({duration})"
    code = f"import subprocess,sys;subprocess.Popen([sys.executable,'-c',{child!r}]);sys.exit(7)"
    request = build_request(code, timeout=timedelta(seconds=1.2) if action == "timeout" else None)
    ticket = save_order(tmp_path, request)
    thread = Thread(target=run_wrapper, args=(tmp_path, ticket))
    thread.start()
    try:
        wait_until(lambda: read_order(tmp_path).exit_code == 7)
        assert read_order(tmp_path).reason is None
        if action == "cancel":
            with write_store(tmp_path) as db:
                db.execute("UPDATE executions SET stop='cancel'")
    finally:
        expired.set()
        thread.join(10)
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

    from seedrail_worker.windows_jobs import ProcessJob, check_empty

    ticket = save_order(tmp_path, build_request("import time;time.sleep(20)"))
    monkeypatch.setattr(
        ProcessJob, "count_processes", Mock(side_effect=OSError("accounting interrupted"))
    )
    with pytest.raises(OSError, match="accounting interrupted"):
        run_wrapper(tmp_path, ticket)
    assert read_order(tmp_path).started_at
    assert not read_order(tmp_path).reason
    wait_until(lambda: check_empty("business-" + ticket))
