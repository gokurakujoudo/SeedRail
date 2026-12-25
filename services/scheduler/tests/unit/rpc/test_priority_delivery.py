"""Check dispatch order and continuation identity at the Worker boundary."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from rpc_examples import make_configs, make_seed
from rpc_scenarios import run_scenario
from seedrail_contracts.task_definitions import InstanceKey
from seedrail_scheduler.domain.execution_records import WorkerSnapshot
from seedrail_scheduler.store.service_runtime import ServiceRuntime


def build_orders(root):
    """Freeze two bookings with execution numbers opposite to their delivery order.

    :param root: Temporary business directory.
    :returns: Low-priority backup first, then high-priority settlement.
    """
    seed = make_seed(root)
    low = replace(seed.tasks[0], priority=1000)
    high = replace(low, key=InstanceKey("settlement", seed.as_of_date), priority=9000)
    return replace(seed, tasks=(low, high))


@pytest.mark.parametrize("restart", [False, True])
def test_deliver_settlement_first(tmp_path, restart):
    """Send the second reservation first over the actual service transport.

    :param tmp_path: Isolated Scheduler journal and Worker root.
    :param restart: Reopen the Scheduler after reserving both slots.
    :returns: None.
    :raises AssertionError: The Worker receives the backup before settlement.
    """
    config, worker, peer = make_configs(tmp_path)
    if restart:
        with ServiceRuntime(config.database) as desk:
            desk.commit_inputs(datetime.now(UTC), WorkerSnapshot("market", 2, managed=True))
            desk.submit_batch("pricing", build_orders(tmp_path))

    async def check_delivery(wire, runtime, host):
        """Record the order accepted at the transport boundary.

        :param wire: Authenticated HTTP applications.
        :param runtime: Scheduler with both bookings.
        :param host: Worker receiving business commands.
        :returns: None.
        :raises AssertionError: Priority ordering was lost during delivery.
        """
        if not restart:
            runtime.submit_batch("pricing", build_orders(tmp_path))
        received = []

        async def record_delivery(request):
            """Observe the actual dispatch body before forwarding it to the Worker.

            :param request: Original peer request.
            :returns: Worker response.
            """
            import json

            if request.url.path == "/v1/dispatches":
                received.append(json.loads(request.content)["order"]["execution_id"])
            return await wire.route_request(request)

        with patch.object(wire.client._transport, "handler", record_delivery):
            await wire.scheduler.run_cycle()
        assert received == [2, 1]

    both = config, worker.model_copy(update={"capacity": 2}), peer
    with patch("rpc_scenarios.make_configs", return_value=both):
        asyncio.run(run_scenario(tmp_path, check_delivery))


def test_bind_continuation_attempt(tmp_path):
    """Pass the actual reservation ID independently of the frozen series authorization.

    :param tmp_path: Temporary Scheduler journal.
    :returns: None.
    :raises AssertionError: The Worker command cannot identify its parent execution.
    """
    seed = make_seed(tmp_path)
    task = replace(seed.tasks[0], task_id="seeder", env=(("SEEDRAIL_CONTINUATION", "grant"),))
    with ServiceRuntime(tmp_path / "clock.sqlite") as desk:
        desk.commit_inputs(datetime.now(UTC), WorkerSnapshot("market", 1), task)
        order = desk.make_order(desk.executions[1])
        assert dict(order.env)["SEEDRAIL_PARENT_EXECUTION"] == "1"
        assert desk.tasks[task.key].spec.env == task.env
