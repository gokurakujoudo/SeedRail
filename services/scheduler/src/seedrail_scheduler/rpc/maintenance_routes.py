"""Control the dispatch boundary independently of all business identities."""

import time
from datetime import UTC, datetime
from typing import Literal

from fastapi import FastAPI, Request
from pydantic import Field, model_validator
from seedrail_contracts.rpc_messages import SchedulerSettings, WireRecord
from seedrail_contracts.rpc_transport import ProtocolError, verify_peer
from seedrail_scheduler.domain.worker_events import MaintenanceControl

from .worker_sessions import WorkerSessions


class MaintenanceRequest(WireRecord):
    """Identify one live runtime and, for release, the specific maintenance window.

    :param action: Requested operation. Waiting only reads the current state.
    :param source: Expected database identity, obtained from status.
    :param frame: Effective pause frame seen by the operator.
    """

    action: Literal["status", "pause", "wait", "resume"]
    source: str = ""
    frame: int = Field(default=0, ge=0, strict=True)

    @model_validator(mode="after")
    def validate_target(self) -> MaintenanceRequest:
        """Reject missing or misplaced runtime and pause identifiers.

        :returns: The validated local intent.
        :raises ValueError: The command could target the wrong maintenance window.
        """
        if (self.action != "status") != bool(self.source.strip()):
            raise ValueError("Specify the Scheduler source for pause, wait and resume only.")
        if (self.action in ("wait", "resume")) != bool(self.frame):
            raise ValueError("Specify the effective pause frame for wait and resume only.")
        return self


class MaintenanceRoutes:
    """Require both the local maintenance credential and the current pause identity."""

    def __init__(self, app: FastAPI, driver: WorkerSessions, config: SchedulerSettings) -> None:
        """Keep maintenance endpoints absent when operators have no separate credential.

        :param app: Loopback service.
        :param driver: Live sessions and the sole writer.
        :param config: Scheduler roles and configured Worker inventory.
        :returns: None.
        """
        self.driver = driver
        self.config = config
        if config.maintenance_token:
            app.get("/v1/maintenance")(self.read_status)
            app.get("/v1/maintenance/inspection")(self.read_inspection)
            app.post("/v1/maintenance")(self.control_dispatch)

    def inspect_workers(self) -> dict[str, dict[str, object]]:
        """List every configured or previously observed Worker, including offline owners.

        :returns: Health, identity and outstanding tickets from each last heartbeat.
        """
        engine = self.driver.engine
        workers: dict[str, dict[str, object]] = {}
        for name in sorted(self.config.workers.keys() | engine.workers.keys()):
            link = self.driver.links.get(name)
            pulse = link.pulse if link else self.driver.expired_pulses.get(name)
            if pulse is None:
                workers[name] = dict(clear=False, connected=False)
                continue
            connected = (
                link is not None
                and link.ready
                and time.monotonic() - link.seen < self.config.silence
            )
            since = engine.maintenance.at or datetime.min.replace(tzinfo=UTC)
            fresh = (
                connected
                and pulse.health.observed_at.utcoffset() is not None
                and pulse.health.observed_at
                >= max(since, self.driver.last_updates.get(name, since))
            )
            workers[name] = dict(
                store_id=pulse.store_id,
                boot=pulse.boot,
                generation=pulse.health.generation,
                connected=connected,
                fresh=fresh,
                active=pulse.active,
                pending=pulse.pending,
                unconfirmed=pulse.unconfirmed,
                blocked=bool(pulse.health.reason),
                clear=fresh
                and not pulse.health.reason
                and pulse.health.available > 0
                and engine.workers[name].online
                and not (
                    pulse.active or pulse.pending or pulse.unconfirmed or pulse.health.occupied
                ),
            )
        return workers

    async def read_inspection(self, request: Request) -> dict[str, object]:
        """Read aggregate maintenance evidence without booking, dispatching or polling.

        :param request: Local operator request carrying the maintenance credential.
        :returns: One observation without task identifiers, credentials or commands.
        :raises ProtocolError: Maintenance access was denied.
        :raises sqlite3.Error: The journal could not be read.
        """
        assert self.config.maintenance_token
        verify_peer(request, self.config.maintenance_token)
        engine = self.driver.engine
        counts = self.inspect_workers()
        workers: dict[str, dict[str, object]] = {}
        for name, entry in counts.items():
            link = self.driver.links.get(name)
            fresh = bool(entry.get("fresh"))
            workers[name] = dict(
                connected=entry["connected"],
                fresh=fresh,
                clear=entry["clear"],
                pending=entry.get("pending"),
                scheduler_port=link.pulse.scheduler_port if link and fresh else None,
            )
        bookings = sum(len(engine.list_bindings(name)) for name in counts)
        paused = engine.maintenance.paused
        return dict(
            release="0.0.15",
            loaded_port=self.config.port,
            history=engine.inspect_history(),
            source=engine.source,
            frame=engine.maintenance.frame,
            paused=paused,
            workers=workers,
            bookings=bookings,
            drained=paused and not bookings and all(w["clear"] for w in counts.values()),
        )

    async def read_status(self, request: Request) -> dict[str, object]:
        """Show bookings and unresolved reports without disclosing command arguments.

        :param request: Local operator request.
        :returns: Durable policy, effective frame, identity and live blockers.
        :raises ProtocolError: The caller lacks the maintenance credential.
        """
        assert self.config.maintenance_token
        verify_peer(request, self.config.maintenance_token)
        engine = self.driver.engine
        workers = self.inspect_workers()
        bindings = [
            dict(
                worker=name,
                execution_id=item.execution_id,
                dispatch_seq=item.dispatch_seq,
                key=item.key,
                version=item.task_instance_version,
                state=item.state,
                accepted_at=item.accepted_at,
                stop=item.stop_reason or ("supersede" if item.key in engine.switching else None),
            )
            for name in workers
            for item in engine.list_bindings(name)
        ]
        policy = engine.maintenance
        return dict(
            source=engine.source,
            paused=policy.paused,
            frame=policy.frame,
            at=policy.at,
            bindings=bindings,
            workers=workers,
            drained=policy.paused and not bindings and all(w["clear"] for w in workers.values()),
        )

    async def control_dispatch(
        self, request: Request, command: MaintenanceRequest
    ) -> dict[str, object]:
        """Commit one dispatch decision without changing timers or existing orders.

        :param request: Authenticated local request.
        :param command: Expected runtime and maintenance window.
        :returns: State after the commit, or the original pause on a repeated request.
        :raises ProtocolError: Wrong identity, stale pause or pending Worker evidence.
        :raises sqlite3.Error: The Scheduler could not commit the requested policy.
        """
        state = await self.read_status(request)
        engine = self.driver.engine
        if command.source != engine.source:
            raise ProtocolError("runtime_changed")
        pause = command.action == "pause"
        if not pause:
            if not engine.maintenance.paused or command.frame != engine.maintenance.frame:
                raise ProtocolError("maintenance_changed")
            if command.action == "wait":
                return state
            if not state["drained"]:
                raise ProtocolError("maintenance_blocked")
        elif engine.maintenance.paused:
            return state
        at = datetime.now(UTC)
        engine.advance_before(at)
        engine.commit_inputs(at, MaintenanceControl(pause, engine.read_revision() + 2, at))
        return await self.read_status(request)
