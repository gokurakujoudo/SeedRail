"""Distinguish late deliveries, alternate prices and held settlement attempts."""

from dataclasses import replace
from datetime import timedelta

import pytest
from scenarios.cash_scenario import BALANCE, CASH_WORKER, CUTOFF, MINUTE
from scenarios.settlement_scenario import make_settlement_key
from seedrail_contracts.cascade_requests import (
    CascadeBatch,
    CascadeRequest,
    RecoveryChoice,
    RecoveryEnvelope,
)
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.seed_batches import SeedBatch
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    DependencyRule,
    TaskDependency,
    TaskSpec,
    TaskState,
)
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
)
from seedrail_scheduler.rpc.recovery_graph import (
    describe_action,
    describe_conditions,
    inspect_paths,
    needs_origin,
)
from seedrail_scheduler.rpc.recovery_routes import build_selection
from seedrail_scheduler.store.service_runtime import ServiceRuntime


def test_recover_sources(tmp_path):
    """Retain evidence of a prior delivery after correcting the upstream quote.

    :param tmp_path: Separate test journal.
    :returns: None.
    :raises AssertionError: The backup or hidden file is selected without permission.
    """
    key = make_settlement_key("provider")
    balance = make_settlement_key("roll")
    spare = make_settlement_key("spare")
    basket = make_settlement_key("basket")
    expr = DependencyGroup(DependencyRule.ANY, (TaskDependency(key), TaskDependency(spare)))
    assert describe_conditions(expr, {key: 1}) is None
    assert describe_conditions(expr, {key: 1, spare: 2}) == dict(n=1, children=[1, 2])
    assert not needs_origin(expr, {key})
    assert needs_origin(expr, {key, spare})
    assert needs_origin(replace(expr, rule=DependencyRule.ALL), {key})
    assert needs_origin(replace(expr, rule=DependencyRule.EXACTLY_N, n=2), {key})
    plan = RecoveryEnvelope(
        principal="alice", folders=("UK",), confirm=False, request=CascadeRequest(key=key)
    )
    registration = SeedBatch(
        1,
        "book",
        key.as_of_date,
        "desk",
        "close",
        "uk",
        (),
        (
            TaskSpec(key, task_id="provider", argv=("market",)),
            TaskSpec(spare, task_id="spare", argv=("standby",), initial_state=TaskState.PAUSED),
            TaskSpec(balance, expr, task_id="roll", argv=("ledger",)),
            TaskSpec(basket, TaskDependency(balance), task_id="nav", argv=("nav",)),
        ),
        scope=("", "UK"),
    )
    with ServiceRuntime(tmp_path / "prices.sqlite") as engine:
        engine.commit_inputs(CUTOFF, registration, CASH_WORKER)
        price = engine.tasks[key]
        assert describe_action(engine, price)[0] == "blocked"
        eid = price.active_id
        engine.commit_inputs(CUTOFF, ExecutionStarted(eid))
        assert describe_action(engine, price)[0] == "interrupt"
        engine.commit_inputs(CUTOFF, ExecutionFinished(eid, 0))
        quote = engine.tasks[balance].active_id
        engine.commit_inputs(CUTOFF, ExecutionStarted(quote), ExecutionFinished(quote, 0))
        engine.commit_inputs(CUTOFF, TaskSpec(make_settlement_key("private"), TaskDependency(key)))
        graph = inspect_paths(engine, plan)
        assert graph.missing and graph.items[quote]["actual"] == [eid]
        assert graph.items[quote]["current_actual"] == [eid]
        assert graph.items[quote]["required"] is False
        assert graph.items[engine.tasks[spare].active_id]["action"] == "context"
        probe = plan.request.model_copy(update=dict(key=balance))
        projected = inspect_paths(engine, plan.model_copy(update=dict(request=probe)))
        assert projected.items[eid]["action"] == "context"
        invalid = probe.model_copy(
            update=dict(
                token=projected.token,
                items=(
                    RecoveryChoice(id=quote, extend=False, paused=True),
                    RecoveryChoice(id=eid, extend=False, paused=True),
                ),
            )
        )
        with pytest.raises(ProtocolError):
            build_selection(invalid, projected, CUTOFF)
        for change in (
            dict(start=key.as_of_date + timedelta(days=1)),
            dict(start=key.as_of_date - timedelta(days=1), end=key.as_of_date - timedelta(days=1)),
        ):
            with pytest.raises(ProtocolError):
                inspect_paths(
                    engine, plan.model_copy(update=dict(request=probe.model_copy(update=change)))
                )
        with pytest.raises(ProtocolError):
            inspect_paths(engine, plan.model_copy(update=dict(folders=("US",))))
        engine.commit_inputs(CUTOFF, TaskControl(key, ControlAction.FORCE_RERUN))
        attempt = engine.tasks[key].active_id
        updated = inspect_paths(engine, plan)
        assert updated.token != graph.token and updated.items[attempt]["bypassed"]
        consumer = updated.items[quote]
        assert consumer["actual"] == [attempt] and consumer["current_actual"] == []
        (evidence,) = consumer["inputs"]
        assert evidence["execution_id"] == eid and evidence["execution_number"] == 1
        assert evidence["task_instance_version"] == 0 and evidence["state"] == "Success"
        assert evidence["parent_id"] == attempt and evidence["correction_count"] == 0
        request = plan.request.model_copy(
            update=dict(
                token=updated.token, items=(RecoveryChoice(id=attempt, extend=False, paused=False),)
            )
        )
        assert build_selection(request, updated, CUTOFF)[0].deadline is None


def test_extend_deadlines(tmp_path):
    """Preserve a later start ceiling and never shorten unlimited orders.

    :param tmp_path: Private local journal.
    :returns: None.
    :raises AssertionError: The confirmed deadline is shortened.
    """
    query = CascadeRequest(key=BALANCE)
    selection = RecoveryEnvelope(principal="alice", folders=("",), confirm=False, request=query)
    with ServiceRuntime(tmp_path / "daily.sqlite") as engine:
        engine.commit_inputs(CUTOFF, TaskSpec(BALANCE, deadline=CUTOFF + 5 * MINUTE))
        graph = inspect_paths(engine, selection)
        choice = RecoveryChoice(id=1, paused=False, extend=True)
        for delay in (1, 10):
            request = query.model_copy(
                update=dict(token=graph.token, items=(choice,), target=CUTOFF + delay * MINUTE)
            )
            assert (
                build_selection(request, graph, CUTOFF)[0].deadline
                == CUTOFF + max(delay, 5) * MINUTE
            )
        engine.switching = frozenset({BALANCE})
        assert describe_action(engine, engine.tasks[BALANCE])[0] == "blocked"
        engine.switching = frozenset()
        engine.executions[1] = replace(engine.executions[1], stop_reason="cancel")
        assert describe_action(engine, engine.tasks[BALANCE])[0] == "blocked"


@pytest.mark.parametrize("rule", [DependencyRule.EXACTLY_N, DependencyRule.AT_LEAST_N])
def test_preview_zero_price_threshold(rule):
    """Allow a contingency report that requires no matching primary provider.

    :param rule: Exact absence or a zero minimum provider count.
    :returns: None.
    :raises AssertionError: The browser incorrectly treats the primary as indispensable.
    """
    primary = make_settlement_key("primary")
    spare = make_settlement_key("standby")
    absent = DependencyGroup(rule, (TaskDependency(primary, "SuccessGroup"),), 0)
    expr = DependencyGroup(DependencyRule.ALL, (absent, TaskDependency(spare)))
    assert not needs_origin(expr, {primary})
    assert describe_conditions(expr, {primary: 42, spare: 43}) == {
        "n": 2,
        "children": [{"n": 0, "children": [42]}, 43],
    }
    assert describe_conditions(expr, {spare: 43}) is None


def test_limit_recovery_extension(tmp_path):
    """Separate a waiting settlement's extension from the next independent rerun.

    :param tmp_path: Isolated settlement journal.
    :returns: None.
    :raises AssertionError: A later rerun silently inherits another execution's deadline.
    """
    original = CUTOFF + 5 * MINUTE
    extended = original + 10 * MINUTE
    now = original + MINUTE
    query = CascadeRequest(key=BALANCE)
    selection = RecoveryEnvelope(principal="alice", folders=("",), confirm=False, request=query)
    with ServiceRuntime(tmp_path / "settlement.sqlite") as engine:
        engine.commit_inputs(CUTOFF, TaskSpec(BALANCE, deadline=original))
        graph = inspect_paths(engine, selection)
        choice = RecoveryChoice(id=1, paused=False, extend=True)
        extend = query.model_copy(update=dict(token=graph.token, items=(choice,), minutes=10))
        items = build_selection(extend, graph, CUTOFF)
        engine.commit_inputs(CUTOFF, CascadeBatch("alice", "extend", "signed", items))
        waiting = inspect_paths(engine, selection).items[1]
        assert waiting["action"] == "reuse" and waiting["deadline"] == extended
        engine.commit_inputs(now, CASH_WORKER)
        engine.commit_inputs(now, ExecutionStarted(1))
        running = inspect_paths(engine, selection).items[1]
        assert running["action"] == "interrupt" and running["deadline"] == original
        engine.commit_inputs(now, ExecutionFinished(1, 0))
        closed = inspect_paths(engine, selection)
        assert closed.items[1]["action"] == "new" and closed.items[1]["deadline"] == original
        reopen = query.model_copy(
            update=dict(
                token=closed.token, items=(RecoveryChoice(id=1, paused=False, extend=False),)
            )
        )
        with pytest.raises(ProtocolError, match="deadline_passed"):
            build_selection(reopen, closed, now)
        assert engine.executions[1].deadline_override == extended


def test_reject_unrepresentable_recovery_target(tmp_path):
    """Reject a local close whose UTC date exceeds the supported year range.

    :param tmp_path: Isolated settlement database.
    :returns: None.
    :raises AssertionError: A bad target escapes validation or changes the waiting order.
    """
    with ServiceRuntime(tmp_path / "offset.sqlite") as engine:
        engine.commit_inputs(CUTOFF, TaskSpec(BALANCE, deadline=CUTOFF + MINUTE))
        query = CascadeRequest(key=BALANCE, target="9999-12-31T23:00:00-05:00")
        envelope = RecoveryEnvelope(principal="desk", folders=("",), confirm=False, request=query)
        plan = inspect_paths(engine, envelope)
        choice = RecoveryChoice(id=1, paused=False, extend=True)
        command = query.model_copy(update=dict(token=plan.token, items=(choice,)))
        with pytest.raises(ProtocolError, match="invalid_deadline"):
            build_selection(command, plan, CUTOFF)
        assert not engine.cascades and engine.executions[1].deadline_override is None


def test_trace_original_correction(tmp_path):
    """Show only authorized evidence and distinguish a withdrawn price on the same execution.

    :param tmp_path: Journal for the desk that owns the latest registered quote.
    :returns: None.
    :raises AssertionError: A withdrawal rewrites an input or a private execution ID leaks.
    """
    key = make_settlement_key("provider")
    base = SeedBatch(
        1,
        "first",
        key.as_of_date,
        "desk",
        "close",
        "uk",
        (),
        (TaskSpec(key, task_id="quote", argv=("prices",)),),
        scope=("", "US"),
    )
    report = replace(
        base,
        seed_id="second",
        as_of_date=BALANCE.as_of_date,
        scope=("", "UK"),
        tasks=(TaskSpec(BALANCE, TaskDependency(key), task_id="value", argv=("ledger",)),),
    )
    plan = RecoveryEnvelope(
        principal="alice", folders=("",), confirm=False, request=CascadeRequest(key=key)
    )
    with ServiceRuntime(tmp_path / "desk.sqlite") as engine:
        engine.commit_inputs(CUTOFF, base, report, CASH_WORKER)
        engine.commit_inputs(CUTOFF, ExecutionStarted(1), ExecutionFinished(1, 0))
        engine.commit_inputs(CUTOFF, TaskControl(key, ControlAction.ABOLISH))
        withdrawn = inspect_paths(engine, plan).items[2]
        assert withdrawn["actual"] == [1] and withdrawn["current_actual"] == []
        assert withdrawn["inputs"][0]["state"] == "Success"
        assert engine.executions[1].state == "Abolished"
        newer = replace(
            base, seed_id="third", scope=("", "UK"), tasks=(replace(base.tasks[0], priority=5),)
        )
        engine.commit_inputs(CUTOFF, newer)
        restricted = inspect_paths(engine, plan.model_copy(update=dict(folders=("UK",))))
        assert restricted.items[2]["parents"] == [3]
        assert restricted.items[2]["inputs"] == restricted.items[2]["actual"] == []
