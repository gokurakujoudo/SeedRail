"""Exercise a shared price dependency and its unrelated restricted branch."""

import pytest
from scenarios.cash_scenario import CASH_WORKER, CUTOFF
from scenarios.settlement_scenario import make_settlement_key
from seedrail_contracts.cascade_requests import (
    CascadeBatch,
    CascadeRequest,
    RecoveryChoice,
    RecoveryEnvelope,
)
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    DependencyRule,
    TaskDependency,
    TaskSpec,
    TaskState,
)
from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted
from seedrail_scheduler.rpc.recovery_graph import inspect_paths
from seedrail_scheduler.rpc.recovery_routes import build_selection, read_record
from seedrail_scheduler.store.service_runtime import ServiceRuntime


def test_bound_diamond(tmp_path):
    """Show a converging publication once even with one missing custodian input.

    :param tmp_path: Isolated journal with one registered desk.
    :returns: None.
    :raises AssertionError: A pending dispatch is recoverable or a missing task is fabricated.
    """
    ticker, close, nav, report, absent = (
        make_settlement_key(name) for name in ("ticker", "close", "nav", "report", "absent")
    )
    with ServiceRuntime(tmp_path / "diamond.sqlite") as engine:
        engine.commit_inputs(
            CUTOFF,
            CASH_WORKER,
            TaskSpec(ticker),
            TaskSpec(close, TaskDependency(ticker)),
            TaskSpec(nav, TaskDependency(ticker)),
            TaskSpec(
                report,
                DependencyGroup(
                    DependencyRule.ALL, tuple(TaskDependency(k) for k in (close, nav, absent))
                ),
            ),
        )
        request = CascadeRequest(key=ticker)
        plan = inspect_paths(
            engine,
            RecoveryEnvelope(principal="alice", folders=("",), request=request, confirm=False),
        )
        assert len(plan.items) == 4 and plan.missing
        row = plan.items[engine.tasks[report].active_id]
        assert len(row["parents"]) == 2 and row["conditions"] is None
        choice = RecoveryChoice(id=plan.roots[0], paused=True, extend=False)
        with pytest.raises(ProtocolError, match="unavailable_selection"):
            build_selection(
                request.model_copy(update=dict(token=plan.token, items=(choice,))), plan, CUTOFF
            )


def test_track_held_valuation(tmp_path):
    """Distinguish a held wait from a replacement even when the trade finishes naturally.

    :param tmp_path: Journal shared by the preview and receipt query.
    :returns: None.
    :raises AssertionError: A pending or stale batch promises another valuation execution.
    """
    ticker, nav = (make_settlement_key(name) for name in ("feed", "nav"))
    with ServiceRuntime(tmp_path / "price.sqlite") as engine:
        engine.commit_inputs(
            CUTOFF, CASH_WORKER, TaskSpec(ticker), TaskSpec(nav, TaskDependency(ticker))
        )
        engine.commit_inputs(CUTOFF, ExecutionStarted(1))
        query = CascadeRequest(key=ticker)
        plan = inspect_paths(
            engine,
            RecoveryEnvelope(
                principal="alice",
                folders=("",),
                request=query,
                confirm=False,
            ),
        )
        choices = tuple(RecoveryChoice(id=i, paused=False, extend=False) for i in plan.items)
        command = query.model_copy(update=dict(token=plan.token, items=choices))
        engine.commit_inputs(
            CUTOFF,
            CascadeBatch("alice", "price", "approved", build_selection(command, plan, CUTOFF)),
        )
        record = engine.cascades["alice", "price"]
        for state in ("waiting", "refresh"):
            if state == "refresh":
                engine.commit_inputs(CUTOFF, ExecutionFinished(1, 0))
            receipt = read_record(engine, record, {""})
            assert receipt["status"] == state
            first, second = receipt["items"]
            assert first["choice"] == "interrupt" and second["choice"] == "reuse"
            assert second["before"] == TaskState.WAIT_DEPENDENCY
            assert second["execution_id"] is None and second["id"] == 2
        assert engine.tasks[nav].attempts == [2]
