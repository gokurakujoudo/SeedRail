"""Trace a withdrawn price feed through pending and dispatched consumers."""

from scenarios.pricing_scenario import (
    EXCHANGE,
    MINUTE,
    MONDAY,
    OPEN_TIME,
    SNAPSHOT,
    VENDOR,
    send_events,
)
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    DependencyRule,
    InstanceKey,
    TaskDependency,
    TaskSpec,
    TaskState,
)
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    DependencyVerdict,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
    WorkerSnapshot,
)
from seedrail_scheduler.runtime.scheduler_core import StepScheduler


def test_withdraw_prices_before_publication():
    """Hold a queued report while two dispatched reports keep their price evidence.

    :returns: None.
    :raises AssertionError: Withdrawal releases stale prices, cancels dispatched work,
        blocks a valid alternative feed or conceals a later failure as the task result.
    """
    scheduler = StepScheduler()
    signed = InstanceKey("pricing.sign_report", MONDAY)
    report = InstanceKey("pricing.publish_report", MONDAY)
    alert = InstanceKey("pricing.import_failure_alert", MONDAY)
    fallback = InstanceKey("pricing.backup_report", MONDAY)
    prices = TaskDependency(EXCHANGE)
    either = DependencyGroup(DependencyRule.ANY, (prices, TaskDependency(VENDOR)))
    desk = WorkerSnapshot("valuation", 2, {"valuation"})
    market = WorkerSnapshot("market", 2, {"prices"})
    opening = send_events(
        scheduler,
        OPEN_TIME,
        desk,
        market,
        TaskSpec(EXCHANGE, tags={"prices"}, expected_exit_codes=[2]),
        TaskSpec(VENDOR, tags={"prices"}),
        TaskSpec(SNAPSHOT, prices, tags={"valuation"}, priority=5500),
        TaskSpec(signed, prices, tags={"valuation"}, priority=5000),
        TaskSpec(report, prices, tags={"valuation"}),
        TaskSpec(fallback, either, tags={"valuation"}),
        TaskSpec(alert, TaskDependency(EXCHANGE, TaskState.FAILURE)),
    )
    inputs = {e.key: e.execution_id for e in opening.dispatches}
    feed = inputs[EXCHANGE]
    vendor = inputs[VENDOR]
    pricing = send_events(
        scheduler,
        OPEN_TIME,
        ExecutionStarted(feed),
        ExecutionFinished(feed, 2),
        ExecutionStarted(vendor),
        ExecutionFinished(vendor, 7),
    )
    running, reserved = pricing.dispatches
    assert (running.key, reserved.key) == (SNAPSHOT, signed)
    assert scheduler.tasks[report].state == TaskState.READY
    assert scheduler.tasks[fallback].decision.evidence[0].execution_id == feed
    send_events(scheduler, OPEN_TIME, ExecutionStarted(running.execution_id))
    revoke = TaskControl(EXCHANGE, ControlAction.ABOLISH)
    expanded = WorkerSnapshot("valuation", 4, {"valuation"})
    withdrawn = send_events(scheduler, OPEN_TIME + MINUTE, expanded, revoke)
    (backup,) = withdrawn.dispatches
    assert backup.key == fallback and backup.inputs[0].execution_id == vendor
    assert withdrawn.occupied["valuation"] == 3
    assert scheduler.tasks[EXCHANGE].state == TaskState.ABOLISHED
    assert scheduler.tasks[report].state == TaskState.WAIT_DEPENDENCY
    assert withdrawn.evaluations[report].verdict == DependencyVerdict.IMPOSSIBLE
    assert scheduler.tasks[SNAPSHOT].state == TaskState.RUNNING
    assert scheduler.tasks[signed].active_id == reserved.execution_id
    for attempt in (running, reserved):
        record = scheduler.executions[attempt.execution_id]
        assert record.inputs[0].execution_id == feed and record.inputs[0].state == TaskState.SUCCESS

    force = TaskControl(EXCHANGE, ControlAction.FORCE_RERUN)
    for code in (0, 2):
        (retry,) = send_events(scheduler, scheduler.now + MINUTE, force).dispatches
        result = send_events(
            scheduler,
            scheduler.now,
            ExecutionStarted(retry.execution_id),
            ExecutionFinished(retry.execution_id, code),
        )
        if code == 0:
            assert result.completed[0].outcome == TaskState.FAILURE
            assert scheduler.tasks[EXCHANGE].state == TaskState.FAILURE
            (notice,) = result.dispatches
            assert notice.key == alert and notice.inputs[0].execution_id == retry.execution_id
            send_events(
                scheduler,
                scheduler.now,
                ExecutionStarted(notice.execution_id),
                ExecutionFinished(notice.execution_id, 0),
            )
        else:
            (released,) = result.dispatches
            assert released.key == report and released.inputs[0].execution_id == retry.execution_id
            assert scheduler.tasks[EXCHANGE].state == TaskState.SUCCESS
        assert scheduler.tasks[alert].state == TaskState.SUCCESS

    final = send_events(
        scheduler,
        scheduler.now,
        ExecutionStarted(reserved.execution_id),
        ExecutionStarted(backup.execution_id),
        ExecutionStarted(released.execution_id),
        *(ExecutionFinished(e.execution_id, 0) for e in (running, reserved, backup, released)),
    )
    assert len(final.completed) == 4 and final.occupied == {"market": 0, "valuation": 0}
    assert scheduler.executions[reserved.execution_id].inputs == reserved.inputs
    assert scheduler.get_next_time() is None
