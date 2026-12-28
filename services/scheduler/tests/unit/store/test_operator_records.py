"""Check that a settlement receipt reports the actual attempt's retry policy."""

from scenarios.cash_scenario import BALANCE, CASH_WORKER, CUTOFF, MINUTE
from seedrail_contracts.cascade_requests import CascadeBatch, RecoveryItem
from seedrail_contracts.management_messages import DeskControl, OperatorCommand
from seedrail_contracts.task_definitions import TaskSpec, TaskState
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionFinished,
    TaskControl,
)
from seedrail_scheduler.store.service_runtime import ServiceRuntime


def test_release_forced_settlement(tmp_path):
    """Keep a forced payment single-shot after a hold, restart and manual release.

    :param tmp_path: Private journal shared by the two Scheduler sessions.
    :returns: None.
    :raises AssertionError: The release promises retries or queues an extra payment.
    """
    path = tmp_path / "payment.sqlite"
    with ServiceRuntime(path) as engine:
        engine.commit_inputs(CUTOFF, TaskSpec(BALANCE, skip_when=True, retries=2))
        engine.commit_inputs(CUTOFF, TaskControl(BALANCE, ControlAction.FORCE_RERUN))
        hold = RecoveryItem(2, TaskState.READY, True, None)
        engine.commit_inputs(CUTOFF, CascadeBatch("alice", "pause", "reviewed", (hold,)))
    with ServiceRuntime(path) as engine:
        release = ControlAction.MARK_AS_READY
        command = OperatorCommand(
            principal="alice",
            request_id="allow-payment",
            source=engine.source,
            control=DeskControl(key=BALANCE, action=release, expected_version=0),
        )
        engine.commit_inputs(
            CUTOFF + MINUTE, CASH_WORKER, TaskControl(BALANCE, release), operation=command
        )
        receipt = engine.operations.find_receipt("alice", command.request_id, command)
        assert receipt["execution_id"] == 2 and receipt["remaining_retries"] == 0
        engine.commit_inputs(CUTOFF + MINUTE, ExecutionFinished(2, error="Payment feed offline."))
        assert len(engine.executions) == 2 and engine.tasks[BALANCE].state == TaskState.ERROR
