"""Commit RPC inputs and scheduling decisions together before answering a peer."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter_ns

from seedrail_contracts.historical_seeds import HistoricalWindow
from seedrail_contracts.management_messages import OperatorCommand
from seedrail_contracts.rpc_messages import WorkerPulse
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.seed_batches import SeedBatch, encode_batch
from seedrail_contracts.worker_dispatch import DispatchRequest
from seedrail_scheduler.domain.execution_records import SchedulerEvent, TaskExecution
from seedrail_scheduler.domain.frame_events import SchedulerFrame
from seedrail_scheduler.runtime.manual_runs import get_priority
from seedrail_scheduler.runtime.scheduler_core import StepScheduler

from .frame_records import save_frame
from .journal_codec import decode_inputs, encode_frame, encode_inputs
from .operator_records import OperatorRecords
from .sqlite_scheduler import SQLiteScheduler


class ServiceRuntime(SQLiteScheduler):
    """Own the network-facing journal on a single event-loop thread."""

    def __init__(self, path: Path) -> None:
        """Revoke replayed capacity before processing downtime timers.

        :param path: Persistent Scheduler journal.
        :returns: None.
        :raises ValueError: A database or replay record is incompatible.
        :raises sqlite3.Error: The runtime cannot be recovered.
        """
        super().__init__(path)
        self._revocations: set[str] = set()
        self.operations = OperatorRecords(self._db)
        self.source: str = self._db.execute("SELECT source FROM service_identity").fetchone()[0]
        if self.workers:
            assert self.now
            self.commit_inputs(self.now, *(replace(w, online=False) for w in self.workers.values()))

    def read_revision(self) -> int:
        """Identify the journal snapshot without posting a clock event.

        :returns: Last committed revision.
        """
        return self._revision

    def count_pending(self, at: datetime) -> dict[str, int]:
        """Inspect live wakeups and reservations without consuming an event.

        :param at: Observation instant used only to classify due timers.
        :returns: Effective timer and pending stop counts.
        """
        totals = dict(due=0, future=0)
        for when, events in self._events.items():
            totals["due" if when <= at else "future"] += sum(
                self._check_event_liveness(event, when) for event in events
            )
        booked = (self.executions[eid] for slots in self._slots.values() for eid in slots)
        totals["stopping"] = sum(bool(a.stop_reason or a.key in self.switching) for a in booked)
        return totals

    def register_store(self, pulse: WorkerPulse) -> None:
        """Prevent a replacement directory or an older boot from taking ownership.

        :param pulse: Verified Worker registration.
        :returns: None.
        :raises ProtocolError: The previous journal cannot be reconciled.
        :raises sqlite3.Error: Identity persistence failed.
        """
        name = pulse.health.worker
        old = self._db.execute(
            "SELECT store_id,boot,generation FROM worker_stores WHERE name=?", (name,)
        ).fetchone()
        if old and (
            old[0] != pulse.store_id
            or old[1] > pulse.boot
            or old[1] == pulse.boot
            and old[2] != pulse.health.generation
        ):
            raise ProtocolError("worker_identity_conflict")
        self._db.execute(
            "INSERT OR REPLACE INTO worker_stores VALUES(?,?,?,?)",
            (name, pulse.store_id, pulse.boot, pulse.health.generation),
        )

    def revoke_capacity(self, name: str) -> None:
        """Remember any online route restored by a failed heartbeat transaction.

        :param name: Worker whose session is no longer valid.
        :returns: None. Its reservations stay with the original Worker.
        """
        self._revocations.add(name)

    def flush_revocations(self) -> None:
        """Journal lost routes before any timer or input can use stale capacity.

        :returns: None. Rollback leaves the revocations pending for the next write.
        :raises sqlite3.Error: The Scheduler still cannot persist the offline routes.
        """
        self.ensure_recovered()
        if changes := tuple(
            replace(w, online=False)
            for name in sorted(self._revocations)
            if (w := self.workers.get(name)) and w.online
        ):
            assert self.now
            self._commit_frame(self.now, changes, None)
        self._revocations.clear()

    def step_frame(self) -> SchedulerFrame:
        """Revoke failed sessions before processing a due timer.

        :returns: The committed timer frame.
        :raises sqlite3.Error: The offline routes or timer could not be saved.
        """
        self.flush_revocations()
        return super().step_frame()

    def advance_before(self, at: datetime) -> None:
        """Commit earlier timers before validating an operation for this frame.

        :param at: Server receipt time. Equal-time events stay in the input frame.
        :returns: None.
        :raises sqlite3.Error: A timer frame could not be saved.
        :raises RuntimeError: Another writer advanced the journal.
        """
        self.flush_revocations()
        while (due := self.get_next_time()) is not None and due < at:
            self.step_frame()

    def commit_inputs(
        self, at: datetime, *events: SchedulerEvent, operation: OperatorCommand | None = None
    ) -> None:
        """Persist a single ordered input batch, its frame and outgoing intents.

        :param at: Receiver time, always at or after the previous frame.
        :param operation: Authenticated intent to persist in the same transaction.
        :param events: Snapshot, command, submission or execution evidence.
        :returns: None.
        :raises ValueError: An input is not replayable.
        :raises sqlite3.Error: The entire transaction rolled back.
        :raises RuntimeError: Another writer advanced the journal.
        """
        self.advance_before(at)
        self._commit_frame(at, events, operation)

    def _commit_frame(
        self, at: datetime, events: tuple[SchedulerEvent, ...], operation: OperatorCommand | None
    ) -> None:
        """Write inputs at a frame boundary after all preceding events have settled.

        :param at: Logical time of this frame.
        :param events: Ordered input batch.
        :param operation: Optional operator receipt.
        :returns: None after the transaction commits.
        :raises sqlite3.Error: The journal could not commit the frame.
        """
        payload = encode_inputs(events)
        with self._write_revision() as rev:
            for item in (
                d for e in events for d in (e.days if isinstance(e, HistoricalWindow) else (e,))
            ):
                if isinstance(item, SeedBatch) and item.submission_id:
                    self._db.execute(
                        "INSERT INTO submissions VALUES(?,?)",
                        (item.submission_id, encode_batch(item)),
                    )
            target = self.tasks.get(operation.get_key()) if operation else None
            previous = target.state if target else None
            previous_priority = get_priority(self, target) if target else None
            StepScheduler.post_events(self, at, *decode_inputs(payload))
            self._db.execute(
                "INSERT INTO runtime_log VALUES(?,'inputs',?,?)", (rev, at.isoformat(), payload)
            )
            start = perf_counter_ns()
            frame = StepScheduler.step_frame(self)
            stop = perf_counter_ns()
            self._db.execute(
                "INSERT INTO runtime_log VALUES(?,'frame',?,?)",
                (rev + 1, at.isoformat(), encode_frame(frame)),
            )
            save_frame(self._db, self, frame, rev + 1)
            if operation:
                self.operations.save_receipt(
                    operation,
                    frame,
                    self.tasks.get(operation.get_key()),
                    self.executions,
                    rev + 1,
                    previous,
                    previous_priority,
                    self.priority_overrides,
                )
            self._revision += 1
        self.overview.observe_frame(frame, rev + 1, (start, stop))

    def submit_batch(
        self, submission: str, batch: SeedBatch, at: datetime | None = None
    ) -> list[object]:
        """Compare a retry against the original request, not its trace label.

        :param submission: Unique business submission identifier.
        :param batch: Resolved immutable definitions.
        :param at: Time already used to validate live registration guards.
        :returns: Most recent per-task receipts.
        :raises ProtocolError: The identifier was reused for another payload.
        :raises ValueError: A command is not valid for a Worker.
        :raises sqlite3.Error: The input could not be committed.
        """
        item = replace(batch, submission_id=submission)
        row = self._db.execute(
            "SELECT request FROM submissions WHERE id=?", (submission,)
        ).fetchone()
        if row:
            if row[0] != encode_batch(item):
                raise ProtocolError("submission_conflict")
        else:
            for task in item.tasks:
                if self.operations.find_owner(task.key):
                    raise ProtocolError("reserved_temporary_identity")
                DispatchRequest(
                    source=self.source,
                    execution_id=1,
                    key=task.key,
                    version=0,
                    attempt=1,
                    worker="validation",
                    argv=task.argv,
                    env=task.env,
                    cwd=task.cwd,
                )
            self.commit_inputs(at or datetime.now(UTC), item)
        return self.read_receipts(submission)

    def read_receipts(self, submission: str) -> list[object]:
        """Return the latest verdict for every task in a submission.

        :param submission: Original submission identifier.
        :returns: JSON-ready receipt list.
        :raises ProtocolError: No matching request was found.
        :raises sqlite3.Error: Reading the journal failed.
        """
        rows = self._db.execute(
            "SELECT receipt FROM seed_results WHERE id=? ORDER BY task", (submission,)
        ).fetchall()
        if not rows:
            raise ProtocolError("unknown_submission", 404)
        return [json.loads(row[0]) for row in rows]

    def list_bindings(self, name: str) -> list[TaskExecution]:
        """Include accepted and running attempts even after their intent was acknowledged.

        :param name: Selected Worker name.
        :returns: All reserved slots for that Worker.
        """
        # Reconcile existing bookings first. Pending sends retain the committed frame order.
        pending = [
            row[0]
            for row in self._db.execute(
                "SELECT execution_id FROM dispatch_intents WHERE worker=? ORDER BY frame_id,ordinal",
                (name,),
            )
        ]
        known = sorted(self._slots[name].difference(pending))
        return [self.executions[eid] for eid in (*known, *pending)]

    def make_order(self, attempt: TaskExecution) -> DispatchRequest:
        """Freeze the exact dispatched task version, including manual bypasses.

        :param attempt: Current reservation.
        :returns: Replayable command for the Worker.
        :raises ValueError: The dispatched command is invalid.
        """
        spec = self.versions[attempt.key][attempt.task_instance_version].spec
        assert attempt.worker
        env = dict(spec.env)
        if spec.task_id == "seeder" and "SEEDRAIL_CONTINUATION" in env:
            env["SEEDRAIL_PARENT_EXECUTION"] = str(attempt.execution_id)
        return DispatchRequest(
            source=self.source,
            execution_id=attempt.execution_id,
            key=attempt.key,
            version=attempt.task_instance_version,
            attempt=attempt.attempt,
            worker=attempt.worker,
            argv=spec.argv,
            env=tuple(sorted(env.items())),
            cwd=spec.cwd,
            deadline=attempt.deadline_override or spec.deadline,
            manual=bool(attempt.manual_action),
            timeout=spec.timeout,
            dispatch_seq=attempt.dispatch_seq,
        )
