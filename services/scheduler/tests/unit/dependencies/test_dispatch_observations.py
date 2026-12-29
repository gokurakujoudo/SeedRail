"""Reconstruct an investment book's fallback quotes at first dispatch."""

from dataclasses import replace

from scenarios.cash_scenario import BALANCE, CASH_WORKER, CUTOFF, MINUTE
from scenarios.settlement_scenario import make_settlement_key
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    DependencyRule,
    TaskDependency,
    TaskSpec,
    TaskState,
)
from seedrail_scheduler.domain.execution_records import (
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
)
from seedrail_scheduler.store.service_runtime import ServiceRuntime


def test_freeze_standby_quote(tmp_path):
    """Observe running candidates even when the release decision was cached earlier.

    :param tmp_path: Private runtime journal.
    :returns: None.
    :raises AssertionError: A later price replaces the evidence for Friday's release.
    """
    main = make_settlement_key("primary")
    standby = make_settlement_key("backup")
    rule = DependencyGroup(DependencyRule.ANY, (TaskDependency(main), TaskDependency(standby)))
    path = tmp_path / "nav.sqlite"
    with ServiceRuntime(path) as engine:
        engine.commit_inputs(
            CUTOFF,
            TaskSpec(main, initial_state=TaskState.PAUSED),
            TaskSpec(standby),
            TaskSpec(BALANCE, rule),
            CASH_WORKER,
        )
        prior = engine.tasks[standby].active_id
        nav = engine.tasks[BALANCE].active_id
        engine.commit_inputs(
            CUTOFF, TaskControl(main, "mark_as_success", reason="Matched OTC fix.")
        )
        assert engine.tasks[BALANCE].state == TaskState.READY
        engine.commit_inputs(CUTOFF + MINUTE, ExecutionStarted(prior))
        engine.commit_inputs(CUTOFF + 2 * MINUTE, replace(CASH_WORKER, capacity=2))
        record = engine.overview.history.dispatches[nav]
        assert record.at == CUTOFF + 2 * MINUTE
        assert record.candidates[0].state == TaskState.MANUALLY_SUCCEEDED
        assert record.candidates[1].state == TaskState.RUNNING
        assert record.candidates[1].execution_id == prior
        assert [v.key for v in engine.executions[nav].inputs] == [main]
        engine.commit_inputs(CUTOFF + 3 * MINUTE, ExecutionFinished(prior, 0))
    with ServiceRuntime(path) as restored:
        assert restored.overview.history.dispatches[nav] == record
        assert restored.tasks[standby].state == TaskState.SUCCESS
        assert prior not in restored.overview.history.consumers
        assert restored.overview.history.consumers[record.candidates[0].execution_id] == [nav]
