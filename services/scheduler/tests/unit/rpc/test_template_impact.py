"""Separate historical dispatch evidence and unissued alternatives during a market rename."""

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from rpc_examples import make_seed
from seedrail_contracts.rpc_messages import DeliveryRecord
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    DependencyRule,
    InstanceKey,
    TaskDependency,
    TaskState,
)
from seedrail_contracts.worker_dispatch import ExecutionReport
from seedrail_scheduler.domain.execution_records import (
    ExecutionFinished,
    ExecutionStarted,
    WorkerSnapshot,
)
from seedrail_scheduler.rpc.runtime_views import RuntimeViews
from seedrail_scheduler.rpc.worker_sessions import WorkerSessions
from seedrail_scheduler.store.service_runtime import ServiceRuntime


def test_trace_price_revision(tmp_path):
    """Trace the old price through actual selection, future references and a paused Seeder.

    :param tmp_path: Private ledger and command paths.
    :returns: None.
    """
    from seedrail_scheduler.rpc.template_impact import ImpactRoutes

    with ServiceRuntime(tmp_path / "quotes.sqlite") as engine:
        seed = make_seed(tmp_path)
        quote = replace(seed.tasks[0], key=InstanceKey('prices("UK").publish', seed.as_of_date))
        worker = WorkerSnapshot("market", 2, managed=True)
        engine.commit_inputs(datetime.now(UTC), worker)
        engine.submit_batch("quote", replace(seed, tasks=(quote,), scope=("", "quotes")))
        sessions = WorkerSessions(engine)
        incorrect = ExecutionReport(
            source=engine.source,
            execution_id=1,
            ticket="late",
            accepted_at=datetime(2020, 1, 1, tzinfo=UTC),
        )
        with pytest.raises(ProtocolError, match="invalid_evidence"):
            sessions.apply_record(
                "market",
                DeliveryRecord(order=engine.make_order(engine.executions[1]), report=incorrect),
            )
        assert sessions.invalid_times == {1}
        engine.commit_inputs(
            datetime.now(UTC), ExecutionStarted(1), ExecutionFinished(1, exit_code=0)
        )
        condition = DependencyGroup(
            DependencyRule.ANY,
            (TaskDependency(quote.key), TaskDependency(InstanceKey("other", seed.as_of_date))),
        )
        nav = replace(
            quote, key=InstanceKey("nav", seed.as_of_date), task_id="nav", depends=condition
        )
        held = replace(
            nav,
            key=InstanceKey("held", seed.as_of_date),
            task_id="held",
            initial_state=TaskState.PAUSED,
        )
        parent = replace(
            quote,
            key=InstanceKey('prices("UK").seeder', seed.as_of_date),
            task_id="seeder",
            initial_state=TaskState.PAUSED,
        )
        engine.submit_batch(
            "desk.roll", replace(seed, tasks=(held, nav, parent), scope=("", "market"))
        )
        engine.submit_batch(
            "secret",
            replace(
                seed,
                tasks=(replace(held, key=InstanceKey("secret", seed.as_of_date)),),
                scope=("", "restricted"),
            ),
        )
        view = ImpactRoutes(RuntimeViews(WorkerSessions(engine), ["market"]))
        roots = ["market", "quotes"]
        access = json.dumps(dict(read_formal=roots, task_view=roots, read_temporary=[]))
        result = asyncio.run(view.read_impact("prices", access))
        assert [item["key"] for item in result["evidence"]] == [nav.key]
        assert result["evidence"][0]["target_number"] == 1
        assert result["candidates"][0]["number"] == 1
        assert [item["key"] for item in result["candidates"]] == [held.key]
        assert result["candidates"][0]["condition"] == "ANY"
        assert result["parents"][0]["paused"] and result["restricted"]
        assert "secret" not in repr(result)
        other = asyncio.run(view.read_impact("price", access))
        assert not other["candidates"] and not other["evidence"]
        limited = json.dumps(dict(read_formal=["market"], task_view=roots, read_temporary=[]))
        hidden = asyncio.run(view.read_impact("prices", limited))
        assert not hidden["evidence"] and not hidden["candidates"]
