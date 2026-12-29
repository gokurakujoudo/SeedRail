"""Expose local Worker commands and an independent heartbeat sender."""

import base64
import logging
import sqlite3
import time
from typing import Literal

import httpx
from fastapi import Request
from pydantic import TypeAdapter
from seedrail_contracts.rpc_messages import (
    BoundCommand,
    DeliveryRecord,
    LogSlice,
    ReportBatch,
    ServiceAddress,
    WorkerSession,
    WorkerSettings,
)
from seedrail_contracts.rpc_transport import ProtocolError, make_server, send_message, verify_peer
from seedrail_contracts.worker_dispatch import WorkerHealth

from ..execution_store import AdmissionClosed
from ..local_worker import LocalWorker
from .delivery_store import DeliveryStore, inspect_order


class WorkerService:
    """Bind one Worker to a single authenticated Scheduler session."""

    def __init__(
        self, host: LocalWorker, config: WorkerSettings, client: httpx.AsyncClient
    ) -> None:
        """Mount the local service without exposing arbitrary file paths.

        :param host: Worker owning process slots.
        :param config: Validated local settings.
        :param client: Client for independent reports.
        :returns: None.
        :raises sqlite3.Error: Persistent registration failed.
        """
        self.store = DeliveryStore(host, config)
        self.config = config
        self.endpoint = ServiceAddress(port=config.scheduler_port, token=config.token)
        self.client = client
        self.lease: WorkerSession | None = None
        self.due = self.retry = 0.0
        self.delay = 0.1
        self.previous: tuple[object, ...] = ()
        self.app = make_server()
        self.app.post("/v1/workers/refresh")(self.refresh_status)
        self.app.post("/v1/dispatches")(self.handle_order)
        self.app.post("/v1/dispatches/withdraw")(self.handle_order)
        self.app.post("/v1/executions/stop")(self.handle_order)
        self.app.post("/v1/executions/query")(self.handle_order)
        self.app.get("/v1/executions/{eid}/logs")(self.read_logs)

    async def refresh_status(self, request: Request) -> WorkerHealth:
        """Probe storage only when the operator requests a recovery.

        :param request: Authenticated local request.
        :returns: Updated admission status for the next heartbeat.
        :raises ProtocolError: The caller is not authorized.
        """
        verify_peer(request, self.config.token)
        health = self.store.host.refresh_status()
        self.due = 0
        return health

    async def handle_order(self, request: Request) -> DeliveryRecord:
        """Execute only a command bound to the current session.

        :param request: Incoming request.
        :returns: Durable evidence from this Worker.
        :raises ProtocolError: Session, destination or operation conflicts.
        :raises ValueError: The command conflicts with a reservation.
        :raises sqlite3.Error: Journal access failed.
        """
        verify_peer(request, self.config.token)
        command = BoundCommand.model_validate_json(await request.body())
        order = command.order
        if (
            command.lease != self.lease
            or order.source != command.lease.source
            or order.worker != self.config.name
        ):
            raise ProtocolError("stale_binding")
        operation = request.url.path.split("/")[-1]
        host = self.store.host
        if operation == "dispatches":
            prior = inspect_order(host.root, order)
            if prior.withdrawn:
                return prior
            try:
                host.submit_request(order)
            except AdmissionClosed:
                return inspect_order(host.root, order, True)
        elif operation == "stop":
            if not command.stop:
                raise ProtocolError("missing_stop", 422)
            prior = inspect_order(host.root, order)
            if not prior.withdrawn:
                host.request_stop(order, command.stop)
        return inspect_order(host.root, order, operation == "withdraw")

    async def read_logs(
        self,
        request: Request,
        eid: int,
        source: str,
        seq: int,
        session: str,
        stream: Literal["stdout", "stderr"],
        offset: int = 0,
        limit: int = 65536,
    ) -> LogSlice:
        """Read bounded binary chunks without decoding character boundaries.

        :param request: Authenticated call.
        :param eid: Attempt identifier.
        :param source: Owning database.
        :param seq: Binding number.
        :param session: Current session.
        :param stream: Whitelisted stream.
        :param offset: Byte position.
        :param limit: Maximum bytes.
        :returns: Chunk with a resumable offset.
        :raises ProtocolError: Invalid session, position or binding.
        :raises OSError: Stream storage is unavailable.
        """
        verify_peer(request, self.config.token)
        if (
            not self.lease
            or (source, session) != (self.lease.source, self.lease.session)
            or offset < 0
            or not 0 < limit <= 262144
        ):
            raise ProtocolError("invalid_log_request", 422)
        from .delivery_store import locate_record

        item, logs = locate_record(self.store.root, source, eid, seq)
        fact = item.report
        assert fact
        path = logs / fact.ticket / stream
        if not path.exists():
            # The ticket is durable before the Wrapper creates the two streams.
            # A prior offset, a launch or a terminal report closes this window.
            if offset == 0 and fact.started_at is None and fact.reason is None:
                raise ProtocolError("awaiting_worker_record", 409)
            raise ProtocolError("stream_unavailable", 404)
        with path.open("rb") as reader:
            if offset > reader.seek(0, 2):
                raise ProtocolError("log_offset_beyond_end", 416)
            reader.seek(offset)
            chunk = reader.read(limit)
            ended = bool(fact.reason and not reader.read(1))
        return LogSlice(
            data=base64.b64encode(chunk).decode(),
            next_offset=offset + len(chunk),
            ended=ended,
            complete=ended and fact.reason not in ("lost", "logs"),
        )

    async def run_cycle(self) -> None:
        """Send changes promptly and retry durable observations with capped backoff.

        :returns: None. A failed peer never cancels an owned process.
        """
        now = time.monotonic()
        if now < self.retry:
            return
        try:
            pulse, records = self.store.read_inventory(self.lease.session if self.lease else "")
            state = (pulse.active, pulse.health.reason, pulse.health.available, pulse.pending)
            if not self.lease or now >= self.due or state != self.previous:
                route = "workers/heartbeat" if self.lease else "workers/register"
                response = await send_message(self.client, self.endpoint, route, pulse)
                self.lease = WorkerSession.model_validate_json(response.content)
                self.previous = state
                self.due = now + self.config.interval if pulse.session else now
            if records:
                assert self.lease
                batch = ReportBatch(lease=self.lease, worker=self.config.name, records=records)
                response = await send_message(self.client, self.endpoint, "reports", batch)
                self.store.confirm_reports(
                    TypeAdapter(dict[str, int]).validate_json(response.content)
                )
            self.delay = 0.1
        except (httpx.HTTPError, sqlite3.Error, ValueError) as error:
            logging.warning(
                "Worker %s will retry synchronization after %s.",
                self.config.name,
                type(error).__name__,
            )
            self.lease = None
            self.retry = now + self.delay
            self.delay = min(5.0, self.delay * 2)
