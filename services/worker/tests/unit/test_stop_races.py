"""Probe narrow timing races with controlled kernel observations."""

from unittest.mock import Mock

import pytest
from seedrail_worker import process_wrapper
from seedrail_worker.execution_store import prepare_store, write_store
from seedrail_worker.output_streams import OutputStreams
from seedrail_worker.wrapper_pool import reserve_ticket
from worker_examples import build_request


@pytest.mark.parametrize(("elapsed", "expected"), [(1.0, "exit"), (1.001, "timeout")])
def test_exit_boundary(tmp_path, monkeypatch, elapsed, expected):
    """A stop loses the race when the tree ends just before termination.

    :param tmp_path: Local journal and log destination.
    :param monkeypatch: Control the monotonic observation without sleeping.
    :param elapsed: Business seconds observed at completion.
    :param expected: Natural exit at equality or timeout after it.
    :returns: None.
    """
    prepare_store(tmp_path, "pricing")
    with write_store(tmp_path) as db:
        report = reserve_ticket(db, build_request(), tmp_path)
        db.execute("UPDATE executions SET stop='cancel'")
    clock = Mock()
    clock.monotonic.return_value = elapsed
    monkeypatch.setattr(process_wrapper, "time", clock)
    job = Mock()
    job.count_processes.side_effect = [1, 0, 0]
    main = Mock()
    main.read_exit.side_effect = [None, 2]
    result = process_wrapper.watch_tree(
        tmp_path, job, main, report, OutputStreams(tmp_path), 0.0, 1.0
    )
    assert result.reason == expected and result.exit_code == 2
    job.stop_processes.assert_not_called()
