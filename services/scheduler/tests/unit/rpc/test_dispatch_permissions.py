"""Apply directory grants to the candidates actually seen at the first dispatch."""

import asyncio
import json
from dataclasses import replace

import pytest
from scenarios.cash_scenario import CASH_WORKER, CUTOFF, MINUTE
from scenarios.settlement_scenario import make_settlement_key
from seedrail_contracts.seed_batches import SeedBatch
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    DependencyRule,
    TaskDependency,
    TaskSpec,
    TaskState,
)
from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted
from seedrail_scheduler.rpc.dispatch_queries import DispatchQueries
from seedrail_scheduler.rpc.runtime_access import RuntimeAccess
from seedrail_scheduler.rpc.runtime_views import RuntimeViews
from seedrail_scheduler.rpc.worker_sessions import WorkerSessions
from seedrail_scheduler.store.service_runtime import ServiceRuntime


@pytest.mark.parametrize("originally_private", [True, False])
def test_protect_unused_quote(tmp_path, originally_private):
    """A later backup feed version cannot change access to the historical pricing rule.

    :param tmp_path: Test-owned valuation journal, reopened before the final query.
    :param originally_private: Whether the unused feed started outside the valuation desk.
    :returns: None.
    :raises AssertionError: History reveals a hidden rule or hides an authorized one.
    """
    price, spare, nav = map(make_settlement_key, ("close", "reserve", "nav"))
    access = json.dumps(
        dict(task_view=[""], read_formal=["desk"], task_execute=[], read_temporary=[])
    )
    posted = SeedBatch(
        1,
        "prices",
        nav.as_of_date,
        "t1",
        "pricing",
        "uk",
        (),
        (TaskSpec(price, task_id="close", argv=("close",)),),
        scope=("", "desk"),
    )
    standby = TaskSpec(spare, task_id="reserve", argv=("old",), initial_state=TaskState.PAUSED)
    before, after = ("private", "desk") if originally_private else ("desk", "private")
    alternate = replace(posted, tasks=(standby,), scope=("", before))
    rule = DependencyGroup(DependencyRule.ANY, (TaskDependency(price), TaskDependency(spare)))
    value = TaskSpec(nav, rule, task_id="nav", argv=("value",))
    path = tmp_path / "fund.db"
    with ServiceRuntime(path) as engine:
        engine.commit_inputs(CUTOFF, CASH_WORKER, posted, alternate)
        source = engine.tasks[price].active_id
        engine.commit_inputs(CUTOFF, ExecutionStarted(source), ExecutionFinished(source, 0))
        engine.commit_inputs(CUTOFF, replace(posted, tasks=(value,)))
        eid = engine.tasks[nav].active_id
        assert [fact.execution_id for fact in engine.executions[eid].inputs] == [source]
        engine.commit_inputs(
            CUTOFF + MINUTE,
            replace(alternate, tasks=(replace(standby, argv=("new",)),), scope=("", after)),
        )
        assert engine.tasks[spare].task_instance_version == 1
    with ServiceRuntime(path) as reopened:
        view = RuntimeViews(WorkerSessions(reopened), [CASH_WORKER.name])
        reader = RuntimeAccess(view, access)
        query = DispatchQueries(view)
        old = asyncio.run(query.read_dispatch(eid, reopened.source, access, "dispatch", 0, 50, 600))
        now = asyncio.run(query.read_dispatch(eid, reopened.source, access, "current", 0, 50, 600))
        assert old["conditions_restricted"] is originally_private
        assert now["conditions_restricted"] is not originally_private
        attempt = reader.read_attempt(eid)
        assert attempt["restricted"] is originally_private
        assert attempt["definition"]["depends"] == (None if originally_private else rule)
        instance = reader.read_task(reopened.tasks[nav])
        assert bool(instance.get("restricted")) is originally_private
        assert instance["dependencies"] == (None if originally_private else rule)
