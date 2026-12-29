"""Exercise the Scheduler HTTP protocol with a deterministic, process-free Worker."""

from datetime import UTC, datetime

import httpx
from seedrail_contracts.rpc_messages import (
    BoundCommand,
    DeliveryRecord,
    ReportBatch,
    ServiceAddress,
    WorkerPulse,
    WorkerSession,
)
from seedrail_contracts.rpc_transport import send_message
from seedrail_contracts.worker_dispatch import ExecutionReport, WorkerHealth
from seedrail_scheduler.rpc.scheduler_service import SchedulerService


class SimulatedWorker:
    """Hold running orders until the load generator releases a batch of reports."""

    def __init__(self, slots: int) -> None:
        """Create an empty simulated inventory.

        :param slots: Maximum number of unfinished commands.
        :returns: None.
        """
        self.slots = slots
        self.started: set[int] = set()
        self.running: dict[int, DeliveryRecord] = {}
        self.scheduler: SchedulerService
        self.lease: WorkerSession
        self.endpoint: ServiceAddress

    async def route_request(self, request: httpx.Request) -> httpx.Response:
        """Route real RPC messages to the Scheduler or simulate a Worker reply.

        :param request: Serialized HTTP request, including its role credential.
        :returns: Actual Scheduler response or serialized Worker observation.
        """
        config = self.scheduler.config
        if request.url.port == config.port:
            return await httpx.ASGITransport(app=self.scheduler.app).handle_async_request(request)
        peer = config.workers["market"]
        assert request.url.port == peer.port
        assert request.headers["Authorization"] == f"Bearer {peer.token}"
        command = BoundCommand.model_validate_json(request.content)
        assert command.lease == self.lease and not command.stop
        order = command.order
        eid = order.execution_id
        assert order.worker == "market" and order.source == self.lease.source
        if request.url.path == "/v1/dispatches":
            assert eid not in self.started and len(self.running) < self.slots
            self.started.add(eid)
            now = datetime.now(UTC)
            self.running[eid] = DeliveryRecord(
                order=order,
                report=ExecutionReport(
                    source=order.source,
                    execution_id=eid,
                    ticket=f"test-{eid}",
                    accepted_at=now,
                    started_at=now,
                ),
            )
        else:
            assert request.url.path == "/v1/executions/query"
        record = self.running.get(eid, DeliveryRecord(order=order))
        assert record.order == order
        return httpx.Response(200, content=record.model_dump_json())

    async def register_worker(self) -> None:
        """Negotiate a lease and confirm admission through a sequenced heartbeat.

        :returns: None when the Worker may accept assignments.
        """
        config = self.scheduler.config
        self.endpoint = ServiceAddress(port=config.port, token=config.workers["market"].token)
        for sequence, route in enumerate(("register", "heartbeat"), 1):
            pulse = WorkerPulse(
                store_id="simulated",
                boot=1,
                session="" if sequence == 1 else self.lease.session,
                health=WorkerHealth(
                    worker="market",
                    generation="first",
                    sequence=sequence,
                    observed_at=datetime.now(UTC),
                    capacity=self.slots,
                    occupied=0,
                    available=self.slots,
                    reason="",
                    blocked_at=None,
                ),
                tags=frozenset(),
                active=(),
                pending=0,
            )
            response = await send_message(
                self.scheduler.client, self.endpoint, f"workers/{route}", pulse
            )
            self.lease = WorkerSession.model_validate_json(response.content)
        assert self.scheduler.driver.engine.workers["market"].online

    async def finish_batch(self, size: int) -> int:
        """Report simultaneous natural exits in one authenticated HTTP request.

        :param size: Maximum records per report.
        :returns: Number of acknowledgements, checked by ticket and revision.
        """
        now = datetime.now(UTC)
        completed = []
        expected = {}
        for eid in list(self.running)[:size]:
            item = self.running.pop(eid)
            assert item.report
            report = item.report.model_copy(
                update=dict(
                    revision=2,
                    main_exit_at=now,
                    finished_at=now,
                    reason="exit",
                    exit_code=0,
                )
            )
            expected[report.ticket] = report.revision
            completed.append(DeliveryRecord(order=item.order, report=report))
        assert completed
        batch = ReportBatch(lease=self.lease, worker="market", records=tuple(completed))
        response = await send_message(self.scheduler.client, self.endpoint, "reports", batch)
        assert response.json() == expected
        return len(completed)
