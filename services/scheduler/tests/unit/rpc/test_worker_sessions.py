"""Reconcile conflicting Worker evidence across sessions and restart boundaries."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from rpc_examples import make_configs, make_seed
from seedrail_contracts.rpc_messages import DeliveryRecord
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.worker_dispatch import ExecutionReport
from seedrail_scheduler.domain.execution_records import ControlAction, TaskControl
from seedrail_scheduler.rpc.worker_sessions import WorkerSessions
from seedrail_scheduler.store.service_runtime import ServiceRuntime
from seedrail_worker.local_worker import LocalWorker
from seedrail_worker.rpc.delivery_store import DeliveryStore


def test_reconcile_boot(tmp_path):
    """A lost heartbeat never releases the only quote reservation.

    :param tmp_path: Independent service journals.
    :returns: None.
    """
    config, worker, _ = make_configs(tmp_path)
    with (
        LocalWorker(worker.root, worker.name, 1) as host,
        ServiceRuntime(config.database) as engine,
    ):
        store = DeliveryStore(host, worker)
        links = WorkerSessions(engine)
        registration, _ = store.read_inventory("")
        lease = links.accept_pulse(registration, True)
        first, _ = store.read_inventory(lease.session)
        assert links.accept_pulse(first, False) == lease
        with pytest.raises(ProtocolError, match="sequence"):
            links.accept_pulse(first, False)
        stale, _ = store.read_inventory("stale")
        with pytest.raises(ProtocolError, match="invalid_session"):
            links.accept_pulse(stale, False)
        with pytest.raises(ProtocolError, match="identity_conflict"):
            links.accept_pulse(stale.model_copy(update={"store_id": "empty-directory"}), True)
        fresh, _ = store.read_inventory(lease.session)
        links.accept_pulse(fresh, False)
        engine.submit_batch("orders", make_seed(tmp_path))
        order = engine.make_order(engine.executions[1])
        accepted = ExecutionReport(
            source=engine.source, execution_id=1, ticket="price", accepted_at=datetime.now(UTC)
        )
        record = DeliveryRecord(order=order, report=accepted)
        links.apply_record("market", record)
        assert not engine.list_pending_dispatches()
        links.expire_sessions(0)
        assert not engine.workers["market"].online and engine.list_bindings("market")[0].accepted_at
        with pytest.raises(ProtocolError):
            engine.read_receipts("missing")
        engine.commit_inputs(datetime.now(UTC), TaskControl(order.key, ControlAction.CANCEL))
        assert engine.executions[1].stop_reason == "cancel"
    with ServiceRuntime(config.database) as restored:
        assert restored.source == order.source
        assert restored.list_bindings("market")[0].stop_reason == "cancel"
        assert not restored.workers["market"].online
        sessions = WorkerSessions(restored)
        sessions.apply_record("market", record)
        for altered in [
            record.model_copy(update={"report": None}),
            record.model_copy(update={"withdrawn": True}),
            record.model_copy(update={"order": order.model_copy(update={"version": 2})}),
            record.model_copy(update={"report": accepted.model_copy(update={"ticket": "reused"})}),
            record.model_copy(
                update={"report": accepted.model_copy(update={"revision": 2, "reason": "exit"})}
            ),
            record.model_copy(
                update={
                    "report": accepted.model_copy(
                        update={
                            "revision": 2,
                            "reason": "interrupt",
                            "finished_at": datetime.now(UTC),
                        }
                    )
                }
            ),
        ]:
            with pytest.raises(ProtocolError):
                sessions.apply_record("market", altered)
        lost = accepted.model_copy(
            update={"revision": 2, "reason": "lost", "finished_at": datetime.now(UTC)}
        )
        sessions.apply_record("market", DeliveryRecord(order=order, report=lost))
        assert restored.executions[1].outcome == "Error"
        with pytest.raises(ProtocolError, match="terminal_conflict"):
            sessions.apply_record(
                "market",
                DeliveryRecord(order=order, report=lost.model_copy(update={"revision": 3})),
            )


def test_temporal_replay(tmp_path):
    """Commit a due time before a later unrelated service request.

    :param tmp_path: Isolated Scheduler database.
    :returns: None.
    """
    settings, _, _ = make_configs(tmp_path)
    day = make_seed(tmp_path)
    now = datetime.now(UTC)
    with ServiceRuntime(settings.database) as runtime:
        runtime.commit_inputs(now, replace(day.tasks[0], not_before=now + timedelta(seconds=5)))
        runtime.commit_inputs(now + timedelta(seconds=8), make_seed(tmp_path, 9))
        assert runtime.executions[1].state == "Ready"
    with ServiceRuntime(settings.database) as restored:
        assert (
            restored.executions[1].state == "Ready"
            and restored.executions[2].state == "WaitDependency"
        )


def test_independent_capacity(tmp_path):
    """Isolate a stale exchange while a healthy Worker can dispatch another group.

    :param tmp_path: Independent journals.
    :returns: None.
    """
    config, worker, _ = make_configs(tmp_path)
    with LocalWorker(worker.root, "market", 1) as host, ServiceRuntime(config.database) as engine:
        sessions = WorkerSessions(engine)
        store = DeliveryStore(host, worker)
        pulse, _ = store.read_inventory("")
        for name in ("market", "rates"):
            hello = pulse.model_copy(
                update={"health": pulse.health.model_copy(update={"worker": name})}
            )
            lease = sessions.accept_pulse(hello, True)
            sessions.accept_pulse(
                hello.model_copy(
                    update={
                        "session": lease.session,
                        "health": hello.health.model_copy(update={"sequence": 40}),
                    }
                ),
                False,
            )
        engine.submit_batch("friday", make_seed(tmp_path))
        sessions.links["market"].seen -= 30
        sessions.expire_sessions(15)
        batch = make_seed(tmp_path, 9)
        engine.submit_batch(
            "monday", replace(batch, tasks=(replace(batch.tasks[0], depends=None),))
        )
        assert engine.executions[2].worker == "rates" and engine.executions[1].worker == "market"
        assert not engine.executions[1].outcome
