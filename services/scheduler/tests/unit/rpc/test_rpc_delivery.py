"""Inject response loss after actual HTTP handlers have committed their decisions."""

import asyncio
import base64
import sqlite3
from datetime import UTC, datetime
from unittest.mock import patch

import httpx
import pytest
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_contracts.rpc_messages import BoundCommand, DeliveryRecord, ReportBatch, SeedDocument
from seedrail_contracts.rpc_transport import send_message
from seedrail_scheduler.domain.execution_records import ControlAction, TaskControl
from seedrail_worker.rpc.delivery_store import inspect_order


async def exercise_drop(wire, runtime, host):
    """Drop the launch response and final acknowledgement for a booking command.

    :param wire: Fault injector.
    :param runtime: Scheduler state.
    :param host: Booking Worker.
    :returns: None.
    """
    doc = SeedDocument(make_seed(wire.root, code="open('record','a').write('x');print('done')"))
    route = "seeds?submission_id=pricing"
    response = await send_message(wire.client, wire.operator, route, doc)
    assert response.json()[0]["status"] == "added"
    assert (await send_message(wire.client, wire.operator, route, doc)).json() == response.json()
    with pytest.raises(httpx.HTTPStatusError):
        await send_message(wire.client, wire.operator, route, SeedDocument(make_seed(wire.root, 9)))
    wire.drop.add("/v1/dispatches")
    await wire.scheduler.run_cycle()
    assert not wire.drop and not runtime.workers["market"].online
    assert runtime.list_pending_dispatches()[0].execution_id == 1
    await wire.scheduler.run_cycle()
    assert not runtime.list_pending_dispatches()
    for _ in range(200):
        if host.query_execution(runtime.source, 1).reason:
            break
        await asyncio.sleep(0.05)
    wire.drop.add("/v1/reports")
    await wire.worker.run_cycle()
    assert wire.worker.lease is None
    assert runtime.executions[1].outcome == "Success"
    count = len(runtime.executions)
    # The database commit can take longer than the first backoff on a busy machine.
    with patch("seedrail_worker.rpc.worker_service.time") as clock:
        clock.monotonic.return_value = wire.worker.retry - 0.001
        await wire.worker.run_cycle()
        assert wire.worker.lease is None and wire.worker.store.read_inventory("")[1]
    wire.worker.retry = 0
    await wire.worker.run_cycle()
    assert not wire.worker.store.read_inventory("")[1]
    assert len(runtime.executions) == count == 1 and (wire.root / "record").read_text() == "x"
    host.logs = wire.root / "new-volume"
    for path in ["executions/1", "seeds/pricing", "executions/1/logs?stream=stdout"]:
        received = await send_message(wire.client, wire.operator, path)
        assert received.is_success
    assert base64.b64decode(received.json()["data"]).strip() == b"done"
    assert received.json()["complete"]
    with pytest.raises(httpx.HTTPStatusError) as truncated:
        await send_message(wire.client, wire.operator, "executions/1/logs?stream=stdout&offset=999")
    assert truncated.value.response.status_code == 416
    for path in [
        "executions/77",
        "executions/77/logs?stream=stderr",
        "executions/1/logs?stream=stdout&offset=-1",
    ]:
        with pytest.raises(httpx.HTTPStatusError):
            await send_message(wire.client, wire.operator, path)
    with pytest.raises(httpx.HTTPStatusError) as denied:
        await send_message(
            wire.client, wire.operator.model_copy(update={"token": "wrong"}), "executions/1"
        )
    assert denied.value.response.status_code == 401 and "wrong" not in denied.value.response.text
    with pytest.raises(httpx.HTTPStatusError):
        await send_message(wire.client, wire.operator, "seeds?submission_id=", doc)


def test_lost_responses(tmp_path):
    """Test idempotent booking and terminal delivery.

    :param tmp_path: Isolated journal.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_drop))


async def exercise_handoff(wire, runtime, host):
    """Invalidate an unaccepted instruction and block delayed delivery.

    :param wire: HTTP services.
    :param runtime: Scheduler state.
    :param host: Worker whose log disk fails.
    :returns: None.
    """
    order = make_seed(wire.root)
    runtime.submit_batch("batch", order)
    attempt = runtime.executions[1]
    request = runtime.make_order(attempt)
    command = BoundCommand(order=request, lease=wire.worker.lease)
    with patch.object(
        host,
        "read_health",
        return_value=host.read_health().model_copy(update={"available": 0, "occupied": 1}),
    ):
        with pytest.raises(httpx.HTTPStatusError) as full:
            await send_message(wire.client, wire.peer, "dispatches", command)
        assert full.value.response.status_code == 503
        assert not inspect_order(host.root, request).withdrawn
    (host.root / "admission.flag").write_bytes(b"0")
    with patch(
        "seedrail_worker.rpc.delivery_store.write_store",
        side_effect=sqlite3.OperationalError("disk full"),
    ):
        await wire.scheduler.run_cycle()
        assert runtime.list_bindings("market")[0].execution_id == 1
    wire.drop.add("/v1/dispatches")
    await wire.scheduler.run_cycle()
    assert not wire.drop and runtime.list_bindings("market")[0].execution_id == 1
    assert inspect_order(host.root, request).withdrawn
    await wire.scheduler.run_cycle()
    assert not runtime.executions[1].worker and runtime.executions[1].dispatch_seq == 1
    assert not host.query_execution(runtime.source, 1)
    result = await wire.client.post(
        f"http://127.0.0.1:{wire.peer.port}/v1/workers/refresh",
        headers={"Authorization": "Bearer " + wire.peer.token},
    )
    assert not result.json()["reason"]
    response = await send_message(wire.client, wire.peer, "dispatches", command)
    assert response.json()["withdrawn"] and not host.pool.live
    with pytest.raises(ValueError, match="withdrawn"):
        host.submit_request(request)
    with pytest.raises(ValueError, match="Conflicting"):
        inspect_order(host.root, request.model_copy(update={"version": 5}))
    await wire.worker.run_cycle()
    assert runtime.executions[1].dispatch_seq == 2
    runtime.commit_inputs(datetime.now(UTC), TaskControl(attempt.key, ControlAction.CANCEL))
    await wire.scheduler.run_cycle()
    assert runtime.executions[1].outcome == "Cancelled" and not host.pool.live
    assert inspect_order(host.root, request, True).withdrawn
    with pytest.raises(httpx.HTTPStatusError):
        await send_message(wire.client, wire.peer, "executions/stop", command)
    late = command.model_copy(update={"stop": "cancel"})
    assert (await send_message(wire.client, wire.peer, "executions/stop", late)).json()["withdrawn"]
    with pytest.raises(httpx.HTTPStatusError):
        await send_message(
            wire.client,
            wire.peer,
            "dispatches",
            command.model_copy(
                update={"lease": command.lease.model_copy(update={"session": "old"})}
            ),
        )
    for seq in [1, 2]:
        with pytest.raises(httpx.HTTPStatusError) as error:
            await send_message(
                wire.client,
                wire.peer,
                f"executions/1/logs?stream=stdout&seq={seq}&source={runtime.source}&session={command.lease.session}",
            )
        assert error.value.response.status_code == 404


def test_refused_order(tmp_path):
    """Ensure a repaired Worker cannot accidentally start a revoked binding.

    :param tmp_path: Private data and flags.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_handoff))


async def exercise_conflict(wire, runtime, host):
    """Reject reports with forged identity and invalidate stale requests.

    :param wire: Test servers.
    :param runtime: Restored engine.
    :param host: Worker for this test.
    :returns: None.
    """
    pulse, _ = wire.worker.store.read_inventory("")
    version = await wire.client.post(
        f"http://127.0.0.1:{wire.operator.port}/v1/workers/register",
        headers={"Authorization": "Bearer " + wire.peer.token},
        json=pulse.model_dump(mode="json") | {"protocol": 2},
    )
    assert version.status_code == 422
    unknown = pulse.model_copy(
        update={"health": pulse.health.model_copy(update={"worker": "unknown"})}
    )
    with pytest.raises(httpx.HTTPStatusError):
        await send_message(wire.client, wire.worker.endpoint, "workers/register", unknown)
    await wire.worker.run_cycle()
    runtime.submit_batch("prices", make_seed(wire.root))
    order = runtime.make_order(runtime.executions[1])
    lease = wire.worker.lease
    missing = ReportBatch(lease=lease, worker="market", records=(DeliveryRecord(order=order),))
    for batch in [
        missing,
        missing.model_copy(update={"lease": lease.model_copy(update={"session": "stale"})}),
    ]:
        with pytest.raises(httpx.HTTPStatusError):
            await send_message(wire.client, wire.worker.endpoint, "reports", batch)
    with pytest.raises(httpx.HTTPStatusError) as malformed:
        await send_message(wire.client, wire.operator, "seeds?submission_id=wrong", missing)
    assert malformed.value.response.status_code == 422
    document = SeedDocument(make_seed(wire.root)).model_dump_json()
    for raw in (
        document.replace('"format_version":1', '"format_version":"1"'),
        '{"format_version":1,' + document[1:],
    ):
        result = await wire.client.post(
            f"http://127.0.0.1:{wire.operator.port}/v1/seeds?submission_id=bad",
            headers={"Authorization": "Bearer " + wire.operator.token},
            content=raw,
        )
        assert result.status_code == 422
    with pytest.raises(httpx.HTTPStatusError) as unavailable:
        await send_message(
            wire.client,
            wire.worker.endpoint,
            "workers/register",
            pulse.model_copy(update={"boot": 2**63 - 1, "store_id": "bad"}),
        )
    assert unavailable.value.response.status_code == 409
    wire.after = lambda: runtime.commit_inputs(
        datetime.now(UTC), TaskControl(order.key, ControlAction.CANCEL)
    )
    await wire.scheduler.run_cycle()
    assert not host.query_execution(runtime.source, 1)
    await wire.scheduler.run_cycle()
    assert runtime.executions[1].outcome == "Cancelled"


def test_stale_messages(tmp_path):
    """Reject stale or incomplete deliveries and prioritize a pending stop.

    :param tmp_path: Private records.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_conflict))


async def exercise_replacement(wire, runtime, host):
    """Verify replacement of a booked but undelivered quote command.

    :param wire: Local services.
    :param runtime: Scheduler journal.
    :param host: Worker that receives the stop before launch.
    :returns: None.
    """
    original = make_seed(wire.root)
    revised = make_seed(wire.root, code="print('new prices')")
    runtime.submit_batch("first", original)
    old = runtime.make_order(runtime.executions[1])
    assert runtime.submit_batch("fix", revised)[0]["status"] == "waiting_for_stop"
    await wire.scheduler.run_cycle()
    assert runtime.executions[1].outcome == "Error"
    assert host.query_execution(runtime.source, 1).reason == "supersede"
    assert runtime.read_receipts("fix")[0]["task_instance_version"] == 1
    assert runtime.executions[2].task_instance_version == 1
    late = BoundCommand(order=old, lease=wire.worker.lease)
    reply = await send_message(wire.client, wire.peer, "dispatches", late)
    assert reply.json()["report"]["reason"] == "supersede" and not host.pool.live
    assert runtime.submit_batch("first", original)[0]["task_instance_version"] == 0
    assert runtime.submit_batch("rollback", original)[0]["status"] == "waiting_for_stop"
    await wire.scheduler.run_cycle()
    assert runtime.read_receipts("rollback")[0]["task_instance_version"] == 2
    assert len(runtime.executions) == 3


def test_version_replacement(tmp_path):
    """Prevent an old launch from running after revision or rollback.

    :param tmp_path: Private service directory.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_replacement))
