"""Serialize overlapping imports and switch the graph only after confirmed stops."""

from dataclasses import replace
from datetime import datetime
from pathlib import Path

from seedrail_contracts.seed_batches import ImportReceipt, ImportStatus, SeedBatch, read_batch
from seedrail_contracts.task_definitions import InstanceKey, TaskSpec, TaskState
from seedrail_scheduler.dependencies.instance_graph import collect_edges
from seedrail_scheduler.domain.execution_records import ExecutionSuperseded, TaskExecution
from seedrail_scheduler.domain.frame_events import StateChange
from seedrail_scheduler.domain.status_events import record_instance

from .cascade_recovery import RecoveryScheduler
from .seed_decisions import decide_revision
from .version_request import VersionRequest as VersionRequest
from .worker_feedback import record_feedback


def requires_worker_stop(active: TaskExecution | None) -> bool:
    """Distinguish a live dispatch from a withdrawn or closed attempt.

    :param active: Current active attempt, or None if the task has no open execution.
    :returns: Whether replacement needs a Worker response before it can take effect.
    """
    return active is not None and active.dispatched_at is not None


class VersionScheduler(RecoveryScheduler):
    """Coordinate stop requests with the scheduler's single writer."""

    def __init__(self) -> None:
        """Start with no reserved keys or deferred submissions.

        :returns: None.
        """
        super().__init__()
        self.versions = self.graph.versions
        self._waiting: list[VersionRequest] = []
        self._pending: list[VersionRequest] = []

    def has_pending_key(self, key: InstanceKey) -> bool:
        """Protect a preview from concurrently staged replacements.

        :param key: Candidate task and date.
        :returns: Whether any batch has reserved the key.
        """
        return key in self.switching or any(key in r.get_keys() for r in self._waiting)

    def conflicts_with_scope(self, key: InstanceKey, scope: tuple[str, ...]) -> bool:
        """Check queued replacements before admitting a competing batch.

        :param key: Logical task and business date.
        :param scope: Incoming folder ancestry.
        :returns: Whether another scope has a pending definition.
        """
        return any(
            key in req.get_keys()
            and (source := req.get_source(key)) is not None
            and source.scope != scope
            for req in (*self._pending, *self._waiting)
        )

    def list_pending_batches(self) -> tuple[SeedBatch, ...]:
        """Expose daily submissions still queued or waiting for old commands to stop.

        :returns: An immutable snapshot without direct events or mutable requests.
        """
        return tuple(
            batch
            for request in (*self._pending, *self._waiting)
            for batch in (request.days or (request.source,))
            if batch is not None
        )

    def list_reserved_seeders(self) -> set[InstanceKey]:
        """Find continuations accepted for delivery but not yet in the live graph.

        A batch can queue behind an ordinary task before reserving any graph nodes.

        :returns: Business dates claimed by queued or draining Seeder definitions.
        """
        return {
            task.key
            for request in (*self._waiting, *self._pending)
            for task in request.specs
            if task.task_id == "seeder"
        }

    def import_seed(self, path: Path, at: datetime) -> ImportReceipt | None:
        """Read a file once and submit it for processing at the specified instant.

        :param path: Explicitly selected local JSON document.
        :param at: Offset-aware scheduler delivery time.
        :returns: Immediate rejection for unreadable input, otherwise None.
            Read the processing frame's receipts for actual registration.
        :raises ValueError: Delivery time is naive or earlier than the current clock.
        """
        try:
            batch = read_batch(path)
        except ValueError as exc:
            return ImportReceipt(str(path), None, ImportStatus.REJECTED, reason=str(exc))
        self.post_events(at, batch)
        return None

    def select_revisions(
        self, batch: SeedBatch
    ) -> tuple[tuple[TaskSpec, ...], dict[InstanceKey, str]]:
        """Keep protected edges in the graph when checking a daily continuation.

        :param batch: Management submission without explicit per-task choices.
        :returns: Candidate definitions and the reason for each retained version.
        """
        retained: dict[InstanceKey, str] = {}
        for spec in batch.tasks:
            if spec.task_id == "seeder":
                continue
            decision, reason = decide_revision(
                batch, spec, self.versions.get(spec.key, []), self.executions
            )
            if decision in {"choose", "keep"}:
                retained[spec.key] = reason
        return tuple(s for s in batch.tasks if s.key not in retained), retained

    def process_requests(self) -> None:
        """Admit independent submissions and preserve order on overlapping keys.

        :returns: None. Each delay is reported once, followed by a final receipt.
        """
        blocked = set(self.switching)
        queue, self._waiting = self._waiting, []
        for request in queue:
            keys = request.get_keys()
            batch, candidates = request.source, request.specs
            # Re-evaluate queued requests against the latest activation and operator decisions.
            if batch and not request.days and (batch.submission_id or "").startswith("desk."):
                candidates, request.retained = self.select_revisions(batch)
            if keys & blocked or self.has_graph_conflict(candidates):
                blocked.update(keys)
                self._waiting.append(request)
                if not request.reported:
                    request.reported = True
                    for key in sorted(keys):
                        self.current_frame.receipts.append(
                            request.make_receipt(
                                key,
                                ImportStatus.QUEUED,
                                reason="An earlier version change must finish first.",
                            )
                        )
                continue
            try:
                request.changes = self.graph.plan_changes(candidates)
                if request.days:
                    # A confirmed replacement must create a version even for equal inputs.
                    request.changes.update((s.key, s) for s in request.specs)
            except ValueError as exc:
                self.current_frame.rejected.append(str(exc))
                for key in sorted(keys):
                    self.current_frame.receipts.append(
                        request.make_receipt(key, ImportStatus.REJECTED, reason=str(exc))
                    )
                continue
            self._reserve_changes(request)
            blocked.update(self.switching)

    def has_graph_conflict(self, specs: tuple[TaskSpec, ...]) -> bool:
        """Detect a possible cycle involving definitions that are still being replaced.

        Follow both current and reserved edges. A new path back to its source
        through a reservation must wait until the actual graph is known.

        :param specs: Submission with no direct write conflict.
        :returns: Whether any proposed edge could create a mixed-version cycle.
        """
        if not self._pending:
            return False
        proposed = collect_edges({spec.key: spec for spec in specs})
        edges = self.graph.upstream | proposed
        for pending in self._pending:
            for key, parents in collect_edges(pending.changes).items():
                edges[key] = edges.get(key, frozenset()) | parents
        for origin in proposed:
            stack = [(origin, False)]
            visited: set[tuple[InstanceKey, bool]] = set()
            while stack:
                key, reserved = stack.pop()
                if key == origin and reserved:
                    return True
                if (key, reserved) not in visited:
                    visited.add((key, reserved))
                    stack.extend(
                        (target, reserved or key in self.switching) for target in edges.get(key, ())
                    )
        return False

    def _reserve_changes(self, request: VersionRequest) -> None:
        """Freeze definitions and close only work that needs no worker acknowledgement.

        :param request: Validated definitions and their source.
        :returns: None. A dispatched attempt retains its slot until confirmed stopped.
        """
        for key in sorted(request.get_keys() - request.changes.keys()):
            self.current_frame.receipts.append(
                request.make_receipt(
                    key,
                    ImportStatus.UNCHANGED,
                    self.tasks[key].task_instance_version,
                    request.retained.get(key, ""),
                )
            )
        if not request.changes:
            return
        self.switching = self.switching.union(request.changes)
        for key in request.changes:
            self._dirty.update(self.graph.downstream.get(key, ()))
            task = self.tasks.get(key)
            if task and task.active_id is not None:
                eid = task.active_id
                if requires_worker_stop(self.executions[eid]):
                    self.current_frame.stop_requests.append(eid)
                else:
                    record_feedback(self, ExecutionSuperseded(eid))
        if self._needs_confirmation(request):
            # Unchanged keys already have final receipts and no longer reserve anything.
            self._pending.append(replace(request, specs=tuple(request.changes.values())))
            for key in request.changes:
                self.current_frame.receipts.append(
                    request.make_receipt(
                        key,
                        ImportStatus.WAITING,
                        len(self.versions.get(key, ())),
                        "Waiting for all displaced workers to stop.",
                    )
                )
        else:
            self._activate_request(request)

    def _needs_confirmation(self, request: VersionRequest) -> bool:
        """Check worker ownership across the entire batch.

        :param request: Frozen replacement definitions.
        :returns: True while a displaced execution still owns a reservation.
        """
        return any(
            key in self.tasks and self.tasks[key].active_id is not None for key in request.changes
        )

    def complete_requests(self) -> None:
        """Commit fully drained batches and retry any deferred comparisons.

        :returns: None. No version becomes visible halfway through a batch.
        """
        for request in self._pending.copy():
            if not self._needs_confirmation(request):
                self._pending.remove(request)
                self._activate_request(request)
        self.process_requests()

    def _activate_request(self, request: VersionRequest) -> None:
        """Replace all edges, create first attempts and wake undispatched children.

        :param request: Accepted definitions with no outstanding reservations.
        :returns: None. The scheduler assigns attempt IDs in logical key order.
        """
        self.graph.activate_changes(request.changes, request.source)
        self.switching = self.switching.difference(request.changes)
        by_date = {d.as_of_date: d for d in request.days}
        for key in request.changes:
            task = self.tasks[key]
            if request.days:
                task.source = by_date[key.as_of_date]
                task.historical = True
            version = task.task_instance_version
            if version:
                previous = self.versions[key][-2]
                self.current_frame.changes.append(
                    StateChange(key, previous.state, task.state, f"Activated version {version}.")
                )
            record_instance(
                self.current_frame.notifications,
                task,
                self.versions[key][-2].state if version else None,
                f"Activated version {version}.",
            )
            self.queue_execution(task)
            if task.spec.skip_when:
                self.finish_execution(
                    task, TaskState.SKIPPED, reason="Seed condition skip_when was true."
                )
            else:
                self.activate_task(task)
            self._dirty.update(self.graph.downstream.get(key, ()))
            status = ImportStatus.REPLACED if version else ImportStatus.ADDED
            self.current_frame.receipts.append(request.make_receipt(key, status, version))
