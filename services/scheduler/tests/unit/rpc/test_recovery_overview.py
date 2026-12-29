"""Trace one selected repair across retries, a restart and a subsequent independent run."""

import json

import pytest
from pydantic import ValidationError
from scenarios.cash_scenario import BALANCE, CASH_WORKER, CUTOFF, MINUTE
from scenarios.settlement_scenario import make_settlement_key
from seedrail_contracts.cascade_requests import (
    CascadeBatch,
    CascadeRequest,
    RecoveryChoice,
    RecoveryEnvelope,
)
from seedrail_contracts.management_messages import DeskControl, OperatorCommand
from seedrail_contracts.seed_batches import SeedBatch
from seedrail_contracts.task_definitions import TaskDependency, TaskSpec
from seedrail_scheduler.domain.execution_records import (
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
)
from seedrail_scheduler.rpc.overview_queries import OverviewQuery, observe_runtime
from seedrail_scheduler.rpc.recovery_graph import inspect_paths
from seedrail_scheduler.rpc.recovery_routes import build_selection
from seedrail_scheduler.rpc.runtime_views import RuntimeViews
from seedrail_scheduler.rpc.worker_sessions import WorkerSessions
from seedrail_scheduler.store.service_runtime import ServiceRuntime


def inspect_repairs(engine, grants=("",), **filters):
    """Observe both books under the operator's current folder rights.

    :param engine: Running ledger.
    :param grants: Authorized formal folders for this request.
    :param filters: Optional directory and expanded receipt.
    :returns: Batches visible without disclosing a hidden source task.
    """
    access = json.dumps(dict(task_view=[""], read_formal=grants, read_temporary=[]))
    day = BALANCE.as_of_date
    query = OverviewQuery(access, day, day, **filters)
    return observe_runtime(RuntimeViews(WorkerSessions(engine), []), query, CUTOFF)["recoveries"]


def test_repair_exchange(tmp_path):
    """Prioritize a late close and keep its automatic retry in the same desk entry.

    :param tmp_path: Isolated daily settlement.
    :returns: None.
    :raises AssertionError: A hidden booking leaks into the graph or an unrelated rerun replaces it.
    """
    path = tmp_path / "exchange.sqlite"
    fixing = make_settlement_key("fixing")
    other = make_settlement_key("other")
    with ServiceRuntime(path) as engine:
        for book, spec in (
            (
                "uk",
                TaskSpec(
                    fixing,
                    argv=("fix",),
                    task_id="fix",
                    retries=1,
                    expected_exit_codes=(0,),
                    priority=10,
                ),
            ),
            (
                "fund",
                TaskSpec(
                    BALANCE, TaskDependency(fixing), argv=("value",), task_id="value", priority=100
                ),
            ),
        ):
            batch = SeedBatch(
                1, book, spec.key.as_of_date, book, book, book, (), (spec,), scope=("", book)
            )
            engine.commit_inputs(CUTOFF, batch)
        engine.commit_inputs(CUTOFF, TaskSpec(other, priority=8000))
        command = CascadeRequest(key=fixing, priority=9999)
        envelope = RecoveryEnvelope(
            principal="trader", folders=("",), confirm=False, request=command
        )
        graph = inspect_paths(engine, envelope)
        selected = tuple(RecoveryChoice(id=i, paused=False, extend=False) for i in (1, 2))
        request = command.model_copy(update=dict(token=graph.token, items=selected))
        choices = build_selection(request, graph, CUTOFF)
        assert graph.items[1]["priority"] == 10
        repair = CascadeBatch("trader", "close", "approved", choices)
        engine.commit_inputs(CUTOFF, repair, CASH_WORKER)
        assert inspect_repairs(engine, folder="uk")["total"] == 1
        assert engine.executions[1].worker and not engine.executions[3].worker
        engine.commit_inputs(CUTOFF, ExecutionStarted(1), ExecutionFinished(1, 7))
        assert engine.tasks[fixing].spec.priority == 10
        assert engine.executions[4].worker
        assert inspect_repairs(engine, ())["total"] == 0
        assert inspect_repairs(engine, folder="unknown")["total"] == 0
        summary = inspect_repairs(engine)
        assert summary["total"] == 1
        ticket = summary["items"][0]["id"]
        assert not summary["items"][0]["tasks"]
        assert inspect_repairs(engine, recovery_offset=10)["items"] == []
        assert inspect_repairs(engine, recovery_offset=10, recovery=ticket)["offset"] == 0
        own = inspect_repairs(engine, ("fund",), recovery=ticket)["items"][0]
        assert len(own["tasks"]) == 1 and not own["tasks"][0]["parents"]
        assert "fixing" not in str(own)
    with ServiceRuntime(path) as engine:
        engine.commit_inputs(
            CUTOFF + MINUTE, CASH_WORKER, ExecutionStarted(4), ExecutionFinished(4, 0)
        )
        record = inspect_repairs(engine, recovery=ticket)["items"][0]
        original, value = record["tasks"]
        assert original["state"] == "Success" and original["execution_id"] == 4
        assert value["parents"] == [fixing] and value["priority"] == 9999
        assert engine.executions[2].worker and not engine.executions[3].worker
        engine.commit_inputs(
            CUTOFF + MINUTE,
            TaskControl(fixing, "force_rerun"),
            ExecutionStarted(2),
            ExecutionFinished(2, 0),
        )
        assert engine.executions[3].worker
        assert inspect_repairs(engine, recovery=ticket)["items"][0]["tasks"][0] == original


def test_limit_manual_priority():
    """Keep zero as the lowest explicit priority and reject malformed overrides.

    :returns: None.
    :raises AssertionError: A boolean or an out-of-range value enters a confirmed recovery.
    """
    assert CascadeRequest(key=BALANCE, priority=0).priority == 0
    assert CascadeRequest(key=BALANCE).priority is None
    for invalid in (-1, 10000, True, "9000", 1.5):
        with pytest.raises(ValidationError):
            CascadeRequest(key=BALANCE, priority=invalid)


def test_observe_interruption(tmp_path):
    """Keep a close in view until its real Worker result resolves the stop race.

    :param tmp_path: Isolated settlement database.
    :returns: None.
    :raises AssertionError: A requested priority takes effect before the batch can apply.
    """
    with ServiceRuntime(tmp_path / "delayed.sqlite") as engine:
        engine.commit_inputs(CUTOFF, CASH_WORKER, TaskSpec(BALANCE))
        engine.commit_inputs(CUTOFF, ExecutionStarted(1))
        request = CascadeRequest(key=BALANCE, priority=0)
        envelope = RecoveryEnvelope(
            principal="trader", folders=("",), confirm=False, request=request
        )
        graph = inspect_paths(engine, envelope)
        selected = (RecoveryChoice(id=1, paused=False, extend=False),)
        choice = request.model_copy(update=dict(token=graph.token, items=selected))
        rows = build_selection(choice, graph, CUTOFF)
        engine.commit_inputs(CUTOFF, CascadeBatch("trader", "pause", "approved", rows))
        waiting = inspect_repairs(engine)["items"][0]
        assert waiting["status"] == "waiting"
        engine.commit_inputs(CUTOFF, ExecutionFinished(1, 0))
        stale = inspect_repairs(engine, recovery=waiting["id"])["items"][0]
        assert stale["status"] == "refresh"
        assert stale["tasks"][0]["priority"] == 3000
        assert stale["tasks"][0]["state"] == "Success"


@pytest.mark.parametrize(
    ("requested", "version", "effective"), [(None, 0, 8000), (8000, 0, 8000), (3000, 1, 3000)]
)
def test_release_repair(tmp_path, requested, version, effective):
    """Compare manual release to the priority of the pending recovery.

    :param tmp_path: Isolated runtime database.
    :param requested: Optional manual release priority.
    :param version: Expected published definition index after release.
    :param effective: Expected dispatch precedence.
    :returns: None.
    :raises AssertionError: Release changes an unrelated definition or misstates the receipt.
    """
    with ServiceRuntime(tmp_path / "release.sqlite") as engine:
        engine.commit_inputs(CUTOFF, TaskSpec(BALANCE))
        request = CascadeRequest(key=BALANCE, priority=8000)
        envelope = RecoveryEnvelope(principal="desk", folders=("",), confirm=False, request=request)
        graph = inspect_paths(engine, envelope)
        selected = (RecoveryChoice(id=1, paused=True, extend=False),)
        choice = request.model_copy(update=dict(token=graph.token, items=selected))
        rows = build_selection(choice, graph, CUTOFF)
        engine.commit_inputs(CUTOFF, CascadeBatch("desk", "hold", "approval", rows))
        view = RuntimeViews(WorkerSessions(engine), [])
        assert view.read_instance(engine.tasks[BALANCE])["priority"] == 8000
        action = DeskControl(
            key=BALANCE, expected_version=0, action="mark_as_ready", priority=requested
        )
        command = OperatorCommand(
            source=engine.source, principal="desk", request_id="release", control=action
        )
        control = TaskControl(BALANCE, "mark_as_ready", priority=requested)
        engine.commit_inputs(CUTOFF, control, CASH_WORKER, operation=command)
        receipt = engine.operations.find_receipt("desk", "release")
        assert receipt and receipt["version"] == version and receipt["priority"] == effective
        assert receipt["previous_priority"] == 8000
        assert view.read_instance(engine.tasks[BALANCE])["priority"] == effective
        eid = engine.tasks[BALANCE].active_id
        engine.commit_inputs(CUTOFF, ExecutionStarted(eid), ExecutionFinished(eid, 0))
        assert view.read_instance(engine.tasks[BALANCE])["priority"] == 3000
