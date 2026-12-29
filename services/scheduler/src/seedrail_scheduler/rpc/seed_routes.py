"""Guard continuation reservations before committing new submissions."""

import json
from datetime import UTC, datetime
from hashlib import sha256

from fastapi import Request
from seedrail_contracts.dependency_order import iterate_targets
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.seed_batches import parse_batch
from seedrail_contracts.seed_graph import SeedGraph
from seedrail_contracts.task_definitions import InstanceKey
from seedrail_scheduler.domain.execution_records import TaskInstance
from seedrail_scheduler.runtime.seed_decisions import decide_revision

from .grid_queries import GridQueries
from .runtime_access import RuntimeAccess


class SeedRoutes(GridQueries):
    """Handle runtime facts and registration for the Management service."""

    async def inspect_graph(self, query: SeedGraph) -> dict[str, object]:
        """Join candidate tasks to their visible first neighbours in one observation.

        :param query: Active template's dependencies and authorized read roots.
        :returns: Selectable local keys and read-only parents or registered children.
        """
        access = RuntimeAccess(self, json.dumps(dict(task_view=query.grants, read_temporary=[])))
        local = {InstanceKey(f"{query.group}.{name}", query.day): name for name in query.parents}
        edges: dict[InstanceKey, set[InstanceKey]] = {key: set() for key in local}
        restricted = False
        for key, name in local.items():
            for parent in query.parents[name]:
                if parent in local or access.permits_key(parent):
                    edges[key].add(parent)
                    edges.setdefault(parent, set())
                else:
                    restricted = True
            # Use the proposed edges for local tasks, even when replacing an old version.
            for child in sorted(self.engine.graph.downstream.get(key, ())):
                if child not in local and access.permits_key(child):
                    edges.setdefault(child, set()).add(key)
        return self.stamp_view(
            items=[
                dict(
                    key=key,
                    name=local.get(key),
                    parents=sorted(parents),
                    version=self.engine.tasks[key].task_instance_version
                    if key in self.engine.tasks and access.permits_key(key)
                    else None,
                )
                for key, parents in edges.items()
            ],
            restricted=restricted,
        )

    def observe_seeder(self, task: TaskInstance) -> str:
        """Bind replacement approval to the attempt and its current dispatch.

        :param task: Registered Seeder version.
        :returns: Stable digest of the observed attempt, excluding credentials.
        """
        last = self.engine.executions[task.attempts[-1]]
        facts = (
            last.execution_id,
            last.state,
            last.dispatch_seq,
            last.worker,
            last.dispatched_at,
            last.accepted_at,
            last.stop_reason,
            task.manual_revision,
            task.correction_count,
        )
        return sha256(json.dumps(facts, default=str).encode()).hexdigest()

    def verify_parent(self, parent: str, execution: int) -> None:
        """Check the originating attempt at the final write boundary.

        :param parent: Management submission that issued the continuation.
        :param execution: Worker execution presenting the continuation.
        :returns: None.
        :raises ProtocolError: The parent is stopped, stopping or superseded.
        """
        attempt = self.engine.executions.get(execution)
        if (
            not attempt
            or not attempt.dispatched_at
            or attempt.stop_reason
            or attempt.key in self.engine.list_reserved_seeders()
            or (task := self.engine.tasks[attempt.key]).active_id != execution
            or task.spec.task_id != "seeder"
            or not task.source
            or task.source.submission_id != "desk." + parent
        ):
            raise ProtocolError("seeder_changed")

    def visible_references(self, access: str) -> dict[str, list[str]]:
        """Identify registered dependency trees a scoped reader may inspect.

        :param access: Current read grants for the Management history request.
        :returns: Local task names grouped by their daily registration ID.
        :raises sqlite3.Error: Temporary task ownership could not be read.
        """
        reader = RuntimeAccess(self, access)
        reader.load_owners()
        refs: dict[str, list[str]] = {}
        for versions in self.engine.versions.values():
            for task in versions:
                submission = task.source.submission_id if task.source else None
                if (
                    submission
                    and submission.startswith("desk.")
                    and task.spec.depends
                    and reader.permits_task(task, detail=True)
                    and reader.permits_conditions(task, task.attempts[-1])
                    and all(
                        reader.permits_evidence(key) for key in iterate_targets(task.spec.depends)
                    )
                ):
                    refs.setdefault(submission, []).append(task.spec.task_id)
        return refs

    async def list_seeders(self, access: str = "") -> dict[str, object]:
        """Return attempts by originating submission, never including credentials.

        :param access: Optional read scope for the Management history list.
        :returns: Historical phases, current continuation ownership and visible references.
        :raises sqlite3.Error: Temporary task ownership could not be read.
        """
        reserved = self.engine.list_reserved_seeders()
        return self.stamp_view(
            references=self.visible_references(access) if access else {},
            reserved=[(key.task_instance_id, key.as_of_date) for key in sorted(reserved)],
            items=[
                dict(
                    group=t.source.task_group_id,
                    scope=t.source.scope,
                    day=key.as_of_date,
                    state=t.phase,
                    version=t.task_instance_version,
                    submission=t.source.submission_id,
                    current=t is self.engine.tasks[key],
                    observation=self.observe_seeder(t),
                    busy=key in reserved
                    or self.engine.executions[t.attempts[-1]].stop_reason is not None,
                    active=t.active_id,
                    execution=t.attempts[-1],
                    attempts=t.attempts,
                    dispatched=self.engine.executions[t.attempts[-1]].dispatched_at is not None,
                )
                for key, versions in self.engine.versions.items()
                for t in versions
                if t.spec.task_id == "seeder" and t.source
            ],
        )

    async def forecast_seed(self, request: Request, access: str) -> dict[str, object]:
        """Compare resolved tasks without reserving keys or issuing a receipt.

        :param request: Proposed business definitions without execution credentials.
        :param access: Verified read roots for dependency filtering.
        :returns: Candidate changes and authorized dependencies at one revision.
        :raises ValueError: The simulated batch is invalid.
        """
        batch = parse_batch(await request.body())
        reader = RuntimeAccess(self, access)
        rows: list[dict[str, object]] = []
        reserved = self.engine.list_reserved_seeders()
        for spec in batch.tasks:
            old = self.engine.tasks.get(spec.key)
            rolling = spec.task_id == "seeder"
            if rolling and (old or spec.key in reserved):
                continue
            conflict = (
                reader.is_temporary_task(spec.key)
                or bool(old and old.source and old.source.scope != batch.scope)
                or self.engine.conflicts_with_scope(spec.key, batch.scope)
            )
            restricted = any(not reader.permits_key(k) for k in iterate_targets(spec.depends))
            decision, reason = decide_revision(
                batch, spec, self.engine.versions.get(spec.key, []), self.engine.executions
            )
            rows.append(
                dict(
                    key=spec.key,
                    status="Skipped" if spec.skip_when else spec.initial_state,
                    change="blocked"
                    if conflict
                    else "added"
                    if not old
                    else "unchanged"
                    if decision != "replace"
                    else "replaced",
                    reason=None if conflict else reason,
                    not_before=spec.not_before,
                    depends=None if restricted else spec.depends,
                    restricted=restricted,
                )
            )
        return self.stamp_view(items=rows, keep=len(rows) != len(batch.tasks))

    async def register_seed(
        self,
        submission: str,
        request: Request,
        expected: int = -1,
        source: str = "",
        grants: str = "[]",
        observation: str = "",
        parent: str = "",
        parent_execution: int = 0,
    ) -> dict[str, object]:
        """Commit a resolved production batch once through the trusted desk.

        :param submission: Stable identifier of one seed request.
        :param request: Authenticated Management connection with a frozen batch.
        :param grants: Verified execution roots, empty for automatic continuations.
        :param observation: Digest of the attempt approved for replacement.
        :param parent: Originating submission for automatic registration.
        :param parent_execution: Dispatched attempt that requested the next day.
        :param expected: Confirmed same-date version, or -1 for a new date.
        :param source: Runtime identity observed before confirmation.
        :returns: Latest receipts and runtime identity.
        :raises ValueError: The document or execution command is invalid.
        :raises ProtocolError: The submission conflicts with a recorded request.
        """
        batch = parse_batch(await request.body())
        if source and source != self.engine.source:
            raise ProtocolError("runtime_changed")
        at = datetime.now(UTC)
        self.engine.advance_before(at)
        if parent:
            self.verify_parent(parent, parent_execution)
        allowed = set(json.loads(grants))
        for spec in batch.tasks:
            if self.engine.operations.find_owner(spec.key) is not None:
                raise ProtocolError("folder_conflict", 403)
            prior = self.engine.tasks.get(spec.key)
            old_path = prior.source.scope if prior and prior.source else ("",)
            if prior and old_path != batch.scope and not allowed.intersection(old_path):
                raise ProtocolError("folder_conflict", 403)
            if self.engine.conflicts_with_scope(spec.key, batch.scope):
                raise ProtocolError("folder_conflict", 409)
            if spec.task_id == "seeder":
                old = prior
                if (
                    spec.key in self.engine.list_reserved_seeders()
                    or (old.task_instance_version if old else -1) != expected
                    or (old is not None and observation != self.observe_seeder(old))
                ):
                    raise ProtocolError("seeder_changed")
        # An overwrite must reserve its observed Seeder in this frame.
        if expected >= 0 and (
            any(self.engine.has_pending_key(spec.key) for spec in batch.tasks)
            or self.engine.has_graph_conflict(self.engine.select_revisions(batch)[0])
        ):
            raise ProtocolError("version_pending")
        rows = self.engine.submit_batch("desk." + submission, batch, at)
        return self.stamp_view(items=rows)

    async def read_seed(self, submission: str) -> dict[str, object]:
        """Reconcile a pending handoff without repeating a write.

        :param submission: Identifier previously supplied by Management.
        :returns: Current outcome for each logical key.
        :raises ProtocolError: The runtime has no matching submission.
        """
        return self.stamp_view(items=self.engine.read_receipts("desk." + submission))
