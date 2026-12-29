"""Preserve the priority actually used by a finished run during registration review."""

from pathlib import Path
from unittest.mock import patch

from seedrail_contracts.cascade_requests import CascadeBatch, RecoveryItem
from seedrail_contracts.historical_seeds import HistoricalRequest
from seedrail_contracts.task_definitions import TaskSpec, TaskState
from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted
from seedrail_scheduler.rpc.history_registration import register_window
from seedrail_scheduler.rpc.runtime_views import RuntimeViews
from seedrail_scheduler.rpc.worker_sessions import WorkerSessions
from seedrail_scheduler.store.service_runtime import ServiceRuntime
from unit.rpc.test_history_dispatch import CLOCK, FRIDAY, NOW, OPEN, TICK, WORKER, make_batch


def test_registered_priority(tmp_path: Path) -> None:
    """Check the receipt after the operator's temporary priority has expired.

    :param tmp_path: Private runtime store.
    :returns: None.
    :raises AssertionError: The last run was assigned the version's default priority.
    """
    with ServiceRuntime(tmp_path / "runtime.sqlite") as engine, patch(CLOCK) as clock:
        view = RuntimeViews(WorkerSessions(engine), ["market"])
        original = TaskSpec(FRIDAY, task_id="calculate_nav", argv=("nav",), not_before=OPEN)
        engine.commit_inputs(NOW, WORKER, make_batch(original, "original"))
        item = RecoveryItem(1, TaskState.WAIT_TIME, False, None, priority=8000)
        engine.commit_inputs(NOW, CascadeBatch("ops", "priority", "approved", (item,)))
        engine.advance_before(OPEN + TICK)
        engine.commit_inputs(OPEN + TICK, ExecutionStarted(1), ExecutionFinished(1, 0))
        clock.now.return_value = OPEN + TICK
        request = HistoricalRequest(days=(make_batch(original, "again"),), grants=("",))
        row = register_window(view, request)["items"][0]
        assert row["execution"] is None and row["latest_execution_id"] == 1
        assert row["before"]["priority"] == row["after"]["priority"] == 3000
        assert row["current_priority"] == 8000 and row["sequence"] == 1
        assert row["latest_ever_dispatched"] and not row["requires_worker_stop"]
