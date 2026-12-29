"""Reconcile Worker generations without borrowing their in-flight slots."""

import sqlite3
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from seedrail_contracts.rpc_messages import DeliveryRecord, WorkerPulse, WorkerSession
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.worker_dispatch import WorkerHealth
from seedrail_scheduler.domain.execution_records import WorkerSnapshot, WorkerUpdate
from seedrail_scheduler.store.service_runtime import ServiceRuntime


@dataclass
class WorkerLink:
    """Track heartbeat freshness separately from the durable execution identity.

    :param lease: Session established by registration.
    :param pulse: Latest accepted capacity report.
    :param seen: Monotonic time of receipt.
    :param ready: Whether the peer has echoed this lease.
    """

    lease: WorkerSession
    pulse: WorkerPulse
    seen: float
    ready: bool = False


class WorkerSessions:
    """Publish only reconciled routing changes to the deterministic engine."""

    def __init__(self, engine: ServiceRuntime) -> None:
        """Start without trusting sessions from a previous process.

        :param engine: Single Scheduler writer.
        :returns: None.
        """
        self.engine = engine
        self.last_cycle: datetime | None = None
        self.invalid_times: set[int] = set()
        self.links: dict[str, WorkerLink] = {}
        self.last_updates: dict[str, datetime] = {}
        self.last_health: dict[str, WorkerHealth] = {}
        self.expired_pulses: dict[str, WorkerPulse] = {}

    def accept_pulse(self, pulse: WorkerPulse, register: bool) -> WorkerSession:
        """Validate a heartbeat before extending a session.

        :param pulse: Authenticated Worker state.
        :param register: Whether a new lease was requested.
        :returns: Lease for commands and durable report delivery.
        :raises ProtocolError: Stale boot, conflicting storage or invalid sequence.
        :raises sqlite3.Error: Registration or capacity could not be persisted.
        """
        health = pulse.health
        name = health.worker
        link = self.links.get(name)
        if (
            link
            and health.generation == link.lease.generation
            and health.sequence <= link.pulse.health.sequence
        ):
            raise ProtocolError("stale_sequence")
        if register:
            try:
                self.engine.register_store(pulse)
            except sqlite3.Error:
                self._discard_session(pulse)
                raise
            lease = WorkerSession(
                source=self.engine.source, session=uuid4().hex, generation=health.generation
            )
            self.links[name] = WorkerLink(lease, pulse, time.monotonic())
            self.update_capacity(name, False)
            return lease
        if not link or (
            link.lease.session,
            link.lease.generation,
            link.pulse.store_id,
            link.pulse.boot,
        ) != (pulse.session, health.generation, pulse.store_id, pulse.boot):
            raise ProtocolError("invalid_session")
        link.pulse = pulse
        link.seen = time.monotonic()
        link.ready = True
        self.update_capacity(name, True)
        return link.lease

    def update_capacity(self, name: str, eligible: bool) -> None:
        """Combine overlapping slot reservations and withhold uncertain capacity.

        :param name: Worker whose route should change.
        :param eligible: Whether this session is fresh.
        :returns: None.
        :raises sqlite3.Error: Storage failed and the Worker must register again.
        """
        pulse = self.links[name].pulse
        try:
            self._commit_capacity(pulse, eligible)
        except sqlite3.Error, RuntimeError, ValueError:
            self._discard_session(pulse)
            raise

    def _discard_session(self, pulse: WorkerPulse) -> None:
        """Keep the last inventory for diagnosis and invalidate the lease.

        :param pulse: Last authenticated inventory for this Worker.
        :returns: None. The next scheduling decision will exclude this Worker.
        """
        name = pulse.health.worker
        self.last_health[name] = pulse.health
        self.expired_pulses[name] = pulse
        self.links.pop(name, None)
        self.engine.revoke_capacity(name)

    def _commit_capacity(self, pulse: WorkerPulse, eligible: bool) -> None:
        """Reconcile a capacity observation with the current reservations.

        :param pulse: Authenticated inventory.
        :param eligible: Whether this session can receive new orders.
        :returns: None. Persist changes through the frame writer.
        :raises sqlite3.Error: The journal could not read or update the route.
        """
        health = pulse.health
        name = health.worker
        bindings = self.engine.list_bindings(name)
        reserved = {(self.engine.source, x.execution_id, x.dispatch_seq) for x in bindings}
        accepted = {
            (self.engine.source, x.execution_id, x.dispatch_seq) for x in bindings if x.accepted_at
        }
        active = set(pulse.active)
        consistent = accepted <= active <= reserved and len(active) == health.occupied
        capacity = max(0, min(health.capacity, len(reserved) + health.available))
        snapshot = WorkerSnapshot(
            name,
            capacity,
            pulse.tags,
            online=eligible and consistent and not health.reason and health.available > 0,
            managed=True,
        )
        if not snapshot.online:
            self.engine.revoke_capacity(name)
        self.engine.flush_revocations()
        if self.engine.workers.get(name) != snapshot:
            self.engine.commit_inputs(datetime.now(UTC), snapshot)

    def find_silent_workers(self, silence: float) -> list[str]:
        """Identify stale routes without invalidating a lease during a status read.

        :param silence: Maximum tolerated seconds without a valid heartbeat.
        :returns: Names checked against the same monotonic instant.
        """
        now = time.monotonic()
        return [name for name, link in self.links.items() if now - link.seen >= silence]

    def expire_sessions(self, silence: float) -> None:
        """Commit offline routes before timer catch-up without closing reservations.

        :param silence: Maximum tolerated seconds without a valid heartbeat.
        :returns: None.
        :raises sqlite3.Error: Offline routes remain pending until storage recovers.
        """
        for name in self.find_silent_workers(silence):
            self._discard_session(self.links[name].pulse)
        self.engine.flush_revocations()

    def apply_record(self, name: str, item: DeliveryRecord) -> None:
        """Commit confirmed evidence before acknowledging its revision.

        :param name: Authenticated reporting Worker.
        :param item: Full assignment and cumulative report.
        :returns: None for applied or duplicate evidence.
        :raises ProtocolError: Conflicting ownership, times, revision or result.
        """
        order = item.order
        eid = order.execution_id
        old = self.engine.executions.get(eid)
        if not old or old.worker != name or self.engine.make_order(old) != order:
            raise ProtocolError("binding_conflict")
        fact = item.report
        now = datetime.now(UTC)
        if item.withdrawn:
            if fact or old.accepted_at:
                raise ProtocolError("withdrawal_conflict")
            self.update_capacity(name, False)
        else:
            if not fact or (fact.source, fact.execution_id) != (order.source, eid):
                raise ProtocolError("report_conflict")
            prior = old.observation
            if prior:
                if prior.ticket != fact.ticket or (
                    prior.revision == fact.revision and prior != fact
                ):
                    raise ProtocolError("revision_conflict")
                if fact.revision <= prior.revision:
                    return
                if (
                    old.outcome
                    or prior.accepted_at != fact.accepted_at
                    or (prior.started_at and prior.started_at != fact.started_at)
                ):
                    raise ProtocolError("terminal_conflict")
            times = [
                x
                for x in (
                    old.dispatched_at,
                    fact.accepted_at,
                    fact.started_at,
                    fact.main_exit_at,
                    fact.finished_at,
                    now,
                )
                if x
            ]
            if any(x.utcoffset() is None for x in times) or times != sorted(times):
                self.invalid_times.add(eid)
                raise ProtocolError("invalid_evidence")
            if (
                bool(fact.reason) != bool(fact.finished_at)
                or fact.reason == "exit"
                and (not fact.started_at or fact.exit_code is None)
                or fact.reason == "expired"
                and (fact.started_at or order.manual or not order.deadline or now <= order.deadline)
                or fact.reason == "interrupt"
                and old.stop_reason != "interrupt"
                or fact.reason == "supersede"
                and old.key not in self.engine.switching
            ):
                raise ProtocolError("invalid_evidence")
        self.engine.commit_inputs(
            datetime.now(UTC), WorkerUpdate(eid, name, order.dispatch_seq, fact)
        )
        self.invalid_times.discard(eid)
        self.last_updates[name] = datetime.now(UTC)
