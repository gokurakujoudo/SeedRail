"""Exercise both HTTP servers over a fault-injecting transport."""

from contextlib import AsyncExitStack
from time import monotonic
from unittest.mock import patch

import httpx
from rpc_examples import make_configs
from seedrail_scheduler.rpc.scheduler_service import SchedulerService
from seedrail_scheduler.store.service_runtime import ServiceRuntime
from seedrail_worker.local_worker import LocalWorker
from seedrail_worker.rpc.worker_service import WorkerService


class WireFaults:
    """Exercise the HTTP bodies and authorization of both applications."""

    def __init__(self):
        """Start with a healthy connection.

        :returns: None.
        """
        self.drop = set()
        self.after = None

    async def route_request(self, request):
        """Lose one selected reply only after the receiving transaction.

        :param request: Outbound HTTP message.
        :returns: ASGI response.
        :raises httpx.ReadTimeout: Fault injected after delivery.
        """
        server = self.scheduler if request.url.port == self.scheduler.config.port else self.worker
        response = await httpx.ASGITransport(app=server.app).handle_async_request(request)
        if self.after:
            callback, self.after = self.after, None
            callback()
        if request.url.path in self.drop:
            self.drop.remove(request.url.path)
            raise httpx.ReadTimeout("Reply lost", request=request)
        return response


async def run_scenario(root, scenario):
    """Bind two real services to a deterministic in-process HTTP transport.

    :param root: Journal and business directory.
    :param scenario: Async business assertions.
    :returns: None after releasing all processes.
    """
    settings, worker, operator = make_configs(root)
    wire = WireFaults()
    async with AsyncExitStack() as stack:
        # These hosts have no background heartbeat. Only explicit scenario steps
        # expire a lease, never wall time spent compiling a business calendar.
        clock = stack.enter_context(patch("seedrail_scheduler.rpc.worker_sessions.time"))
        clock.monotonic.return_value = monotonic()
        runtime = stack.enter_context(ServiceRuntime(settings.database))
        host = stack.enter_context(LocalWorker(worker.root, worker.name, worker.capacity))
        client = await stack.enter_async_context(
            httpx.AsyncClient(transport=httpx.MockTransport(wire.route_request), trust_env=False)
        )
        wire.scheduler = SchedulerService(runtime, settings, client)
        wire.worker = WorkerService(host, worker, client)
        wire.client = client
        wire.operator = operator
        wire.root = root
        wire.peer = settings.workers[worker.name]
        await wire.worker.run_cycle()
        await wire.worker.run_cycle()
        assert runtime.workers["market"].online
        await scenario(wire, runtime, host)
