"""Receive snapshots, durable results and explicitly submitted Seeds."""

from typing import Literal

import httpx
from fastapi import Depends, Request
from seedrail_contracts.rpc_messages import (
    LogSlice,
    ReportBatch,
    SchedulerSettings,
    WorkerPulse,
    WorkerSession,
)
from seedrail_contracts.rpc_transport import ProtocolError, make_server, send_message, verify_peer
from seedrail_contracts.seed_batches import parse_batch
from seedrail_contracts.task_definitions import CLOSED_STATES
from seedrail_scheduler.store.service_runtime import ServiceRuntime

from .dispatch_driver import DispatchDriver
from .maintenance_routes import MaintenanceRoutes
from .management_routes import ManagementRoutes


class SchedulerService:
    """Expose the RPC boundary on the Scheduler event-loop thread."""

    def __init__(
        self, engine: ServiceRuntime, config: SchedulerSettings, client: httpx.AsyncClient
    ) -> None:
        """Bind service routes to one runtime writer.

        :param engine: Recovered journal.
        :param config: Local credentials and allowed destinations.
        :param client: Outbound loopback transport.
        :returns: None.
        """
        self.driver = DispatchDriver(engine)
        self.config = config
        self.client = client
        self.app = make_server()
        self.app.router.dependencies.append(Depends(self.verify_recovery))
        MaintenanceRoutes(self.app, self.driver, config)
        self.management = ManagementRoutes(self.driver, config)
        self.management.router.get("/executions/{eid}/logs", response_model=None)(self.read_logs)
        self.app.include_router(self.management.router)
        self.app.post("/v1/workers/register")(self.receive_pulse)
        self.app.post("/v1/workers/heartbeat")(self.receive_pulse)
        self.app.post("/v1/reports")(self.receive_reports)
        self.app.post("/v1/seeds")(self.submit_seed)
        self.app.get("/v1/seeds/{submission_id}")(self.lookup_seed)
        self.app.get("/v1/executions/{eid}")(self.read_execution)
        self.app.get("/v1/executions/{eid}/logs", response_model=LogSlice)(self.read_logs)

    async def verify_recovery(self) -> None:
        """Check replay and withhold stale capacity between dispatch cycles.

        :returns: None when the full journal is readable.
        :raises sqlite3.Error: The previous rollback still cannot be read.
        :raises ValueError: The saved decisions cannot be reproduced.
        """
        self.driver.engine.ensure_recovered()
        for name in self.driver.find_silent_workers(self.config.silence):
            self.driver.engine.revoke_capacity(name)

    def verify_worker(self, request: Request, name: str) -> None:
        """Authenticate against the configured endpoint, never a supplied URL.

        :param request: Registration or report.
        :param name: Worker claim.
        :returns: None.
        :raises ProtocolError: Unknown Worker or wrong credential.
        """
        if name not in self.config.workers:
            raise ProtocolError("unknown_worker", 403)
        verify_peer(request, self.config.workers[name].token)

    async def receive_pulse(self, request: Request, pulse: WorkerPulse) -> WorkerSession:
        """Accept a registration or a sequenced health observation.

        :param request: Local call.
        :param pulse: Current Worker identity and capacity.
        :returns: Validated binding session.
        :raises ProtocolError: Authorization or registration failed.
        """
        self.verify_worker(request, pulse.health.worker)
        return self.driver.accept_pulse(pulse, request.url.path.endswith("/register"))

    async def receive_reports(self, request: Request) -> dict[str, int]:
        """Acknowledge persisted execution revisions.

        :param request: Authenticated transport.
        :returns: Confirmed revisions indexed by local ticket.
        :raises ProtocolError: Conflicting evidence or expired session.
        """
        batch = ReportBatch.model_validate_json(await request.body())
        self.verify_worker(request, batch.worker)
        link = self.driver.links.get(batch.worker)
        if not link or link.lease != batch.lease:
            raise ProtocolError("invalid_session")
        receipts: dict[str, int] = {}
        for item in batch.records:
            if not item.report:
                raise ProtocolError("missing_report")
            self.driver.apply_record(batch.worker, item)
            receipts[item.report.ticket] = item.report.revision
        return receipts

    async def submit_seed(self, request: Request, submission_id: str) -> list[object]:
        """Commit an explicit submission from the Seeder.

        :param request: Local operator request.
        :param submission_id: Stable retry key.
        :raises ValueError: The submitted Seed is malformed.
        :returns: Current per-task receipts.
        :raises ProtocolError: Credential, submission or identity conflict.
        """
        verify_peer(request, self.config.token)
        if not submission_id.strip():
            raise ProtocolError("missing_submission", 422)
        batch = parse_batch(await request.body())
        if (
            submission_id.startswith("desk.")
            or batch.scope != ("",)
            or any(
                self.driver.engine.operations.find_owner(t.key) is not None
                or self.driver.engine.conflicts_with_scope(t.key, batch.scope)
                or (old := self.driver.engine.tasks.get(t.key))
                and old.source
                and old.source.scope != ("",)
                for t in batch.tasks
            )
        ):
            raise ProtocolError("folder_conflict", 403)
        return self.driver.engine.submit_batch(submission_id, batch)

    async def lookup_seed(self, request: Request, submission_id: str) -> list[object]:
        """Query queued, waiting and final import outcomes.

        :param request: Local operator request.
        :param submission_id: Stable retry key.
        :returns: Latest receipts.
        :raises ProtocolError: Unauthorized or unknown submission.
        """
        verify_peer(request, self.config.token)
        return self.driver.engine.read_receipts(submission_id)

    async def read_execution(self, request: Request, eid: int) -> dict[str, object]:
        """Separate the attempt result from the logical task status.

        :param request: Operator request.
        :param eid: Original execution number.
        :returns: Public execution evidence without environment variables.
        :raises ProtocolError: Unauthorized or unknown attempt.
        """
        verify_peer(request, self.config.token)
        engine = self.driver.engine
        attempt = engine.executions.get(eid)
        if not attempt:
            raise ProtocolError("unknown_execution", 404)
        return dict(
            execution_id=eid,
            state=attempt.state,
            instance_state=engine.tasks[attempt.key].state,
            version=attempt.task_instance_version,
            worker=attempt.worker,
            dispatch_seq=attempt.dispatch_seq,
            report=attempt.observation,
        )

    async def read_logs(
        self,
        request: Request,
        eid: int,
        stream: Literal["stdout", "stderr"],
        offset: int = 0,
        limit: int = 65536,
    ) -> LogSlice | dict[str, object]:
        """Proxy a bounded chunk to the confirmed original Worker.

        :param request: Authenticated operator call.
        :param eid: Execution to inspect.
        :param stream: Output channel.
        :param offset: First requested byte.
        :param limit: Maximum response bytes before encoding.
        :returns: Chunk and next byte offset.
        :raises ProtocolError: No authorized live Worker owns the request.
        """
        private = request.url.path.startswith("/v1/management/")
        if not private:
            verify_peer(request, self.config.token)
        engine = self.driver.engine
        if private and request.query_params.get("source") != engine.source:
            raise ProtocolError("runtime_changed")
        item = engine.executions.get(eid)
        if not item:
            raise ProtocolError("unknown_execution", 404)
        if not item.worker:
            raise ProtocolError("not_dispatched", 409)
        if item.worker not in self.driver.links:
            raise ProtocolError("worker_offline", 503)
        lease = self.driver.links[item.worker].lease
        path = f"executions/{eid}/logs?source={engine.source}&session={lease.session}&seq={item.dispatch_seq}&stream={stream}&offset={offset}&limit={limit}"
        try:
            response = await send_message(self.client, self.config.workers[item.worker], path)
            chunk = LogSlice.model_validate_json(response.content)
            if private:
                return self.management.stamp_view(
                    execution_id=eid, stream=stream, **chunk.model_dump()
                )
            return chunk
        except httpx.HTTPStatusError as error:
            code = error.response.json()["code"]
            if code == "unknown_execution":
                if item.state in CLOSED_STATES:
                    raise ProtocolError("worker_record_missing", 404) from error
                raise ProtocolError("awaiting_worker_record", 409) from error
            raise ProtocolError(code, error.response.status_code) from error
        except httpx.HTTPError as error:
            raise ProtocolError("log_unavailable", 503) from error

    async def run_cycle(self) -> None:
        """Advance the real-time service clock.

        :returns: None after processing all registered peers once.
        """
        await self.driver.advance_service(self.config, self.client)
