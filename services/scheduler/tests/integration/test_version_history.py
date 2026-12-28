"""Follow the price result used by valuations across revisions and withdrawals."""

from dataclasses import replace

import pytest
from scenarios.pricing_scenario import (
    EXCHANGE,
    LOCAL_WORKER,
    OPEN_TIME,
    SNAPSHOT,
    VENDOR,
    send_events,
)
from seedrail_contracts.task_definitions import TaskDependency, TaskSpec, TaskState
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionFinished,
    ExecutionStarted,
    ExecutionSuperseded,
    TaskControl,
)
from seedrail_scheduler.runtime.scheduler_core import StepScheduler


def test_withdraw_latest_prices():
    """Keep release evidence immutable when withdrawing the latest success after three versions.

    :returns: None.
    :raises AssertionError: Old successes escape, a rerun changes version or a dispatched task loses evidence.
    """
    scheduler = StepScheduler()

    def advance_market(*events):
        """Apply a distinct frame at the same logical instant.

        :param events: Market data reports or operator requests.
        :returns: Completed frame.
        :raises AssertionError: The scheduler rejects any event.
        """
        return send_events(scheduler, OPEN_TIME, *events)

    def finish_price(code):
        """Complete the current price import on the local worker.

        :param code: Return code accepted only when zero.
        :returns: Completed frame.
        :raises AssertionError: Any report is rejected.
        """
        eid = scheduler.tasks[EXCHANGE].active_id
        return advance_market(ExecutionStarted(eid), ExecutionFinished(eid, code))

    prices = TaskSpec(EXCHANGE, argv=("feed", "primary"), expected_exit_codes=[0])
    release = TaskSpec(SNAPSHOT, TaskDependency(EXCHANGE))
    advance_market(LOCAL_WORKER, prices, release)
    first = finish_price(0).dispatches[0]
    assert first.inputs[0].task_instance_version == 0 and first.inputs[0].execution_id == 1
    advance_market(replace(prices, argv=("feed", "vendor")))
    finish_price(0)
    winner = scheduler.tasks[EXCHANGE].result_id
    advance_market(
        replace(prices, argv=("feed", "backup")),
        TaskSpec(VENDOR, TaskDependency(EXCHANGE), tags={"sign"}),
    )
    assert scheduler.tasks[VENDOR].state == TaskState.WAIT_DEPENDENCY
    finish_price(0)
    prices_now = scheduler.tasks[EXCHANGE]
    assert prices_now.task_instance_version == 2 and prices_now.state == TaskState.SUCCESS
    assert prices_now.result_id == prices_now.attempts[0] != winner
    evidence = scheduler.tasks[VENDOR].decision.evidence
    assert [(item.task_instance_version, item.execution_id) for item in evidence] == [
        (2, prices_now.result_id)
    ]
    advance_market(TaskControl(EXCHANGE, ControlAction.ABOLISH))
    assert scheduler.tasks[VENDOR].state == TaskState.WAIT_DEPENDENCY
    assert scheduler.executions[first.execution_id] == first
    assert scheduler.executions[1].state == scheduler.executions[winner].state == TaskState.SUCCESS
    latest = prices_now.attempts[0]
    for code, outcome, visible in [
        (4, TaskState.FAILURE, TaskState.FAILURE),
        (0, TaskState.SUCCESS, TaskState.SUCCESS),
    ]:
        run = advance_market(TaskControl(EXCHANGE, ControlAction.FORCE_RERUN)).dispatches[0]
        assert run.task_instance_version == 2
        assert finish_price(code).completed[0].outcome == outcome
        assert prices_now.state == visible
    assert prices_now.attempts == [latest, 6, 7] and len(scheduler.versions[EXCHANGE]) == 3
    assert scheduler.tasks[VENDOR].decision.evidence[0].task_instance_version == 2


@pytest.mark.parametrize(
    "stage,old_result,visible",
    [
        ("paused", TaskState.ERROR, TaskState.FAILURE),
        ("ready", TaskState.ABOLISHED, TaskState.FAILURE),
        ("dispatched", TaskState.ERROR, TaskState.FAILURE),
        ("returned", TaskState.SUCCESS, TaskState.FAILURE),
    ],
)
def test_compare_replacement_results(stage, old_result, visible):
    """Show a failed feed correction independently of the superseded source.

    :param stage: State of the feed before the correction.
    :param old_result: Expected outcome of the old attempt.
    :param visible: Expected logical status after correction.
    :returns: None.
    :raises AssertionError: Replacement retries v0 or exposes the wrong result.
    """
    scheduler = StepScheduler()
    initial = TaskState.PAUSED if stage == "paused" else TaskState.INITIALIZED
    old = TaskSpec(EXCHANGE, initial_state=initial, retries=4)
    send_events(scheduler, OPEN_TIME, old)
    changes = [TaskSpec(EXCHANGE, expected_exit_codes=[0])]
    if stage in ("dispatched", "returned"):
        send_events(scheduler, OPEN_TIME, LOCAL_WORKER)
        changes.append(ExecutionSuperseded(1))
        if stage == "returned":
            changes.extend([ExecutionStarted(1), ExecutionFinished(1, 0)])
    else:
        changes.append(LOCAL_WORKER)
    switched = send_events(scheduler, OPEN_TIME, *changes)
    assert switched.completed[0].outcome == old_result
    assert switched.dispatches[0].execution_id == 2 and switched.dispatches[0].attempt == 1
    send_events(scheduler, OPEN_TIME, ExecutionStarted(2), ExecutionFinished(2, 1))
    assert scheduler.executions[2].outcome == TaskState.FAILURE
    assert scheduler.tasks[EXCHANGE].state == visible and scheduler.get_next_time() is None
