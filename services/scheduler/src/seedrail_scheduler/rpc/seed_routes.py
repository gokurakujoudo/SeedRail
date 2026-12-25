"""Guard continuation reservations before committing new submissions."""

import json

from fastapi import Request
from seedrail_contracts.dependency_order import iterate_targets
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.seed_batches import parse_batch

from .grid_queries import GridQueries
from .runtime_access import RuntimeAccess


class SeedRoutes(GridQueries):
    """Handle runtime facts and registration for the Management service."""

    async def list_seeders(self) -> dict[str, object]:
        """Return attempts by originating submission, never including credentials.

        :returns: Historical phases and current continuation ownership.
        """
        reserved = self.engine.list_reserved_seeders()
        return self.stamp_view(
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
                    busy=key in reserved,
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
            rows.append(
                dict(
                    key=spec.key,
                    status="Skipped" if spec.skip_when else spec.initial_state,
                    change="blocked"
                    if conflict
                    else "added"
                    if not old
                    else "unchanged"
                    if old.get_registered_spec() == spec
                    else "replaced",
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
    ) -> dict[str, object]:
        """Commit a resolved production batch once through the trusted desk.

        :param submission: Stable identifier of one seed request.
        :param request: Authenticated Management connection with a frozen batch.
        :param grants: Verified execution roots, empty for automatic continuations.
        :param expected: Confirmed same-date version, or -1 for a new date.
        :param source: Runtime identity observed before confirmation.
        :returns: Latest receipts and runtime identity.
        :raises ValueError: The document or execution command is invalid.
        :raises ProtocolError: The submission conflicts with a recorded request.
        """
        batch = parse_batch(await request.body())
        if source and source != self.engine.source:
            raise ProtocolError("runtime_changed")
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
                old = self.engine.tasks.get(spec.key)
                if (
                    spec.key in self.engine.list_reserved_seeders()
                    or (old.task_instance_version if old else -1) != expected
                ):
                    raise ProtocolError("seeder_changed")
        rows = self.engine.submit_batch("desk." + submission, batch)
        return self.stamp_view(items=rows)

    async def read_seed(self, submission: str) -> dict[str, object]:
        """Reconcile a pending handoff without repeating a write.

        :param submission: Identifier previously supplied by Management.
        :returns: Current outcome for each logical key.
        :raises ProtocolError: The runtime has no matching submission.
        """
        return self.stamp_view(items=self.engine.read_receipts("desk." + submission))
