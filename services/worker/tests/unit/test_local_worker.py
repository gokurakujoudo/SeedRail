"""Check concurrent dispatch, lifecycle ownership and latched admission."""

import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from seedrail_worker import local_worker
from seedrail_worker.local_worker import LocalWorker
from seedrail_worker.windows_jobs import ProcessJob
from worker_examples import build_request, wait_until


@pytest.fixture
def publish_at(monkeypatch: pytest.MonkeyPatch) -> Callable[[float], None]:
    """Drive the real health thread one wakeup at a time.

    :param monkeypatch: Replace only the Worker's timer and shutdown signal.
    :returns: A function that runs one sampling cycle at a chosen monotonic time.
    """
    now = 0.0
    parked, wake = Event(), Event()

    def new_signal() -> SimpleNamespace:
        """Give each Worker a fresh shutdown flag on restart.

        :returns: The three signal operations used by LocalWorker.
        """
        parked.clear()
        wake.clear()
        closed = Event()

        def wait_tick(timeout: float) -> bool:
            """Park until the test advances time or closes this Worker.

            :param timeout: Sampling interval requested by the health loop.
            :returns: Whether the Worker is shutting down.
            :raises AssertionError: The test failed to drive the publisher.
            """
            parked.set()
            assert timeout > 0 and wake.wait(30)
            wake.clear()
            return closed.is_set()

        def stop_sampling() -> None:
            """Wake the publisher on shutdown.

            :returns: None.
            """
            closed.set()
            wake.set()

        return SimpleNamespace(is_set=closed.is_set, wait=wait_tick, set=stop_sampling)

    def advance_timer(instant: float) -> None:
        """Wait for the publisher to finish exactly one sample.

        :param instant: Simulated monotonic time in seconds.
        :returns: None.
        :raises AssertionError: The publisher failed to reach a sampling boundary.
        """
        nonlocal now
        assert parked.wait(10) and instant >= now
        parked.clear()
        now = instant
        wake.set()
        assert parked.wait(10)

    monkeypatch.setattr(local_worker, "Event", new_signal)
    monkeypatch.setattr(local_worker, "time", SimpleNamespace(monotonic=lambda: now))
    return advance_timer


def test_duplicate_delivery(tmp_path):
    """Repeated concurrent sends start one exchange feed with one reservation.

    :param tmp_path: Private journal for both Worker sessions.
    :returns: None.
    """
    order = build_request("import time;time.sleep(15)")
    with LocalWorker(tmp_path, "pricing", 1) as host:
        with pytest.raises(OSError):
            LocalWorker(tmp_path, "pricing", 1)
        assert host.query_execution("daily", 1) is None
        with ThreadPoolExecutor(6) as callers:
            tickets = {r.ticket for r in callers.map(host.submit_request, [order] * 6)}
        assert len(tickets) == 1 and host.read_health().occupied == 1
        for changed in [build_request(), build_request(version=1), build_request(worker="rates")]:
            with pytest.raises(ValueError):
                host.submit_request(changed)
        with pytest.raises(RuntimeError, match="occupied"):
            host.submit_request(build_request(execution_id=2))
        wait_until(lambda: host.query_execution("daily", 1).started_at)
        assert host.submit_request(order).ticket in tickets
        assert host.request_stop(order).reason is None
        host.request_stop(order, "supersede")
        wait_until(lambda: host.query_execution("daily", 1).reason == "cancel")
        first = host.submit_request(order)
        assert first.ticket in tickets and first.exit_code is None
        assert host.read_health().available == 1
        assert host.submit_request(build_request(source="night")).ticket not in tickets
        wait_until(lambda: host.query_execution("night", 1).reason == "exit")
        assert host.request_stop(build_request(source="night")).exit_code == 0
        wait_until(lambda: not host.pool.live)
    with pytest.raises(RuntimeError, match="closed"):
        host.submit_request(order)
    with LocalWorker(tmp_path, "pricing", 1) as host:
        assert host.submit_request(order) == first
        assert host.read_health().available == 1
    with pytest.raises(ValueError, match="belongs"):
        LocalWorker(tmp_path, "other", 2)


def test_reordered_stops(tmp_path):
    """A version switch can precede a delayed dispatch.

    :param tmp_path: Worker history.
    :returns: None.
    """
    with pytest.raises(ValueError):
        LocalWorker(tmp_path, "pricing", 0)
    with LocalWorker(tmp_path, "pricing", 1) as host:
        request = build_request()
        stopped = host.request_stop(request, "supersede")
        assert stopped.reason == "supersede" and not stopped.started_at
        assert host.submit_request(request) == stopped
        with pytest.raises(ValueError):
            host.request_stop(build_request(worker="rates"))
        assert host.read_health().available == 1


def test_log_recovery(tmp_path: Path, publish_at: Callable[[float], None]) -> None:
    """Unblock a repaired volume only after manual validation.

    :param tmp_path: Directory with an initially unusable log volume.
    :param publish_at: Simulate periodic health reports and immediate state changes.
    :returns: None.
    """
    snapshots = []
    path = tmp_path / "archive"
    path.touch()
    request = build_request()
    with LocalWorker(
        tmp_path, "pricing", 2, logs=path, monitor=snapshots.append, interval=1.0
    ) as host:
        host.submit_request(request)
        wait_until(lambda: host.query_execution("daily", 1).reason == "logs")
        publish_at(0.0)
        publish_at(0.99)
        assert len(snapshots) == 1 and snapshots[0].blocked_at
        publish_at(1.0)
        assert len(snapshots) == 2 and snapshots[-1].blocked_at
        assert snapshots[-1].available == 0 and snapshots[-1].reason
        assert host.submit_request(request).reason == "logs"
        assert not host.refresh_status().available
        with pytest.raises(RuntimeError):
            host.submit_request(build_request(execution_id=2))
        path.unlink()
        assert not host.read_health().available
    with LocalWorker(tmp_path, "pricing", 2, logs=path, monitor=snapshots.append) as host:
        assert host.read_health().blocked_at
        publish_at(1.0)
        assert snapshots[-1].generation == host.generation
        assert snapshots[-1].reason
        assert host.refresh_status().available == 2
        publish_at(1.0)
        assert snapshots[-1].available == 2
        assert not snapshots[-1].reason and not snapshots[-1].blocked_at
        host.submit_request(build_request(execution_id=2))
        wait_until(lambda: host.query_execution("daily", 2).exit_code == 0)
        assert host.query_execution("daily", 1).reason == "logs"


def test_monitor_outage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, publish_at: Callable[[float], None]
) -> None:
    """Storage and notification errors have separate effects on admission.

    :param tmp_path: Private control directory.
    :param monkeypatch: Scope a journal read failure and a failed Wrapper launch.
    :param publish_at: Advance the monitor retry interval without delaying the test.
    :returns: None.
    """
    receiver = Mock(side_effect=ConnectionError("Monitor unavailable"))
    with LocalWorker(tmp_path, "pricing", 1, monitor=receiver, interval=1.0) as host:
        publish_at(0.0)
        assert "unavailable" in host.monitor_error
        assert host.read_health().available == 1
        receiver.side_effect = None
        publish_at(0.99)
        assert "unavailable" in host.monitor_error and receiver.call_count == 1
        publish_at(1.0)
        assert not host.monitor_error and receiver.call_count == 2
        with monkeypatch.context() as patch:
            patch.setattr(
                host.pool, "reconcile_jobs", Mock(side_effect=sqlite3.OperationalError("disk full"))
            )
            assert "disk full" in host.read_health().reason
        assert not host.read_health().available
        assert host.refresh_status().available == 1
        monkeypatch.setattr(ProcessJob, "start_process", Mock(side_effect=OSError(5, "denied")))
        result = host.submit_request(build_request())
        assert result.reason == "launch" and "5" in result.detail
        assert host.read_health().available == 1


def test_abandoned_dispatch(tmp_path):
    """An interrupted service must never relaunch an accepted order.

    :param tmp_path: Shared location across a controlled shutdown.
    :returns: None.
    """
    request = build_request("import time;time.sleep(30)")
    with LocalWorker(tmp_path, "pricing", 1) as host:
        ticket = host.submit_request(request).ticket
        wait_until(lambda: host.query_execution("daily", 1).started_at)
    with LocalWorker(tmp_path, "pricing", 1) as host:
        wait_until(lambda: host.submit_request(request).reason == "lost")
        assert host.submit_request(request).ticket == ticket
        assert not host.pool.live


def test_publisher_shutdown(tmp_path):
    """Close between timer wakeup and sampling without accessing a closed journal.

    :param tmp_path: Private Worker directory.
    :returns: None.
    """
    with LocalWorker(tmp_path, "pricing", 1) as worker:
        worker.closed.set()
        worker.publisher.join(2)
        closed = Mock()
        closed.wait.return_value = False
        closed.is_set.return_value = True
        worker.closed = closed
        sequence = worker.sequence
        worker.publish_health()
        assert worker.sequence == sequence


def test_version_fence(tmp_path):
    """Keep revision one queued until revision zero actually stops.

    :param tmp_path: Private booking journal.
    :returns: None.
    """
    from seedrail_contracts.task_definitions import InstanceKey

    first = build_request("import time;time.sleep(20)")
    with LocalWorker(tmp_path, "pricing", 2) as worker:
        worker.submit_request(first)
        with pytest.raises(RuntimeError, match="still owns"):
            worker.submit_request(build_request(execution_id=2, version=1))
        other = build_request(execution_id=3, key=InstanceKey("settlement", first.key.as_of_date))
        worker.submit_request(other)
        assert worker.query_execution("daily", 2) is None
        assert worker.read_health().occupied == 2
        worker.request_stop(first, "supersede")
        wait_until(lambda: worker.query_execution("daily", 1).reason == "supersede")
        wait_until(lambda: worker.query_execution("daily", 3).reason == "exit")
