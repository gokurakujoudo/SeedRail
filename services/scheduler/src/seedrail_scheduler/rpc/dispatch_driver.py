"""Deliver committed assignments independently to each registered Worker."""

import asyncio
import logging
from datetime import UTC, datetime

import httpx
from seedrail_contracts.rpc_messages import BoundCommand, DeliveryRecord, SchedulerSettings
from seedrail_contracts.rpc_transport import ProtocolError, send_message

from .worker_sessions import WorkerLink, WorkerSessions


class DispatchDriver(WorkerSessions):
    """Own per-Worker asynchronous sends, leaving the frame writer responsive."""

    async def synchronize_worker(
        self, name: str, link: WorkerLink, config: SchedulerSettings, client: httpx.AsyncClient
    ) -> None:
        """Reconcile original IDs before submitting uncertain requests again.

        :param name: Selected Worker.
        :param link: Session captured before network I/O.
        :param config: Fixed destinations.
        :param client: Loopback HTTP client.
        :returns: None. Delivery failures retain reservations for a later cycle.
        :raises ProtocolError: Caught locally to isolate inconsistent Worker evidence.
        """
        peer = config.workers[name]
        try:
            for attempt in self.engine.list_bindings(name):
                order = self.engine.make_order(attempt)
                stop = attempt.stop_reason or (
                    "supersede" if attempt.key in self.engine.switching else None
                )
                command = BoundCommand(lease=link.lease, order=order, stop=stop)
                route = "executions/stop" if stop else "executions/query"
                response = await send_message(client, peer, route, command)
                record = DeliveryRecord.model_validate_json(response.content)
                if self.links.get(name) is not link:
                    return
                if not record.report and not record.withdrawn:
                    if attempt.accepted_at or stop:
                        raise ProtocolError("missing_accepted_order")
                    if (
                        attempt != self.engine.executions[attempt.execution_id]
                        or attempt.key in self.engine.switching
                    ):
                        continue
                    expired = (
                        not order.manual and order.deadline and datetime.now(UTC) > order.deadline
                    )
                    path = (
                        "dispatches/withdraw"
                        if expired or link.pulse.health.reason
                        else "dispatches"
                    )
                    response = await send_message(client, peer, path, command)
                    record = DeliveryRecord.model_validate_json(response.content)
                if self.links.get(name) is link and record.order == order:
                    self.apply_record(name, record)
        except (httpx.HTTPError, ProtocolError, ValueError) as error:
            if self.links.get(name) is link:
                self.update_capacity(name, False)
            logging.warning(
                "Check Worker %s. Reconciliation failed with %s.", name, type(error).__name__
            )

    async def advance_service(self, config: SchedulerSettings, client: httpx.AsyncClient) -> None:
        """Expire leases and process due timers without advancing into the future.

        :param config: Service heartbeat and destination configuration.
        :param client: HTTP client shared across independent peer calls.
        :returns: None after one pass.
        """
        self.expire_sessions(config.silence)
        now = datetime.now(UTC)
        while (due := self.engine.get_next_time()) is not None and due <= now:
            self.engine.step_frame()
        await asyncio.gather(
            *(
                self.synchronize_worker(name, link, config, client)
                for name, link in list(self.links.items())
                if link.ready
            )
        )
        self.last_cycle = datetime.now(UTC)
