"""Exercise a shared price dependency and its unrelated restricted branch."""

import pytest
from scenarios.cash_scenario import CASH_WORKER, CUTOFF
from scenarios.settlement_scenario import make_settlement_key
from seedrail_contracts.cascade_requests import CascadeRequest, RecoveryChoice, RecoveryEnvelope
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    DependencyRule,
    TaskDependency,
    TaskSpec,
)
from seedrail_scheduler.rpc.recovery_graph import inspect_paths
from seedrail_scheduler.rpc.recovery_routes import build_selection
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
