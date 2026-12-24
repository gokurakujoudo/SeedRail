"""Expose private, read-only projections and serialized Management commands."""

from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, Query, Request
from seedrail_contracts.management_messages import OperatorCommand
from seedrail_contracts.rpc_messages import SchedulerSettings
from seedrail_contracts.rpc_transport import ProtocolError, verify_peer
from seedrail_contracts.seed_batches import SeedBatch, parse_batch
from seedrail_contracts.task_definitions import InstanceKey, TaskState
from seedrail_scheduler.domain.execution_records import TaskControl

from .runtime_views import RuntimeViews
from .worker_sessions import WorkerSessions


class ManagementRoutes(RuntimeViews):
    """Authorize a dedicated Management client, separate from the publisher."""

    def __init__(self, driver: WorkerSessions, settings: SchedulerSettings) -> None:
        """Mount only explicitly supported service operations.

        :param driver: Scheduling service.
        :param settings: Local credentials and worker names.
        :returns: None.
        """
        super().__init__(driver, sorted(settings.workers))
        self.token = settings.management_token
        self.router = APIRouter(prefix="/v1/management", dependencies=[Depends(self.check_peer)])
        self.router.get("/seeders", response_model=None)(self.list_seeders)
        self.router.get("/identity", response_model=None)(self.read_identity)
        self.router.get("/workers", response_model=None)(self.read_workers)
        self.router.get("/instances", response_model=None)(self.list_instances)
        self.router.get("/instances/detail", response_model=None)(self.get_instance)
        self.router.get("/executions", response_model=None)(self.list_executions)
        self.router.get("/executions/{eid}", response_model=None)(self.get_execution)
        self.router.get("/receipts/{request_id}", response_model=None)(self.get_receipt)
        self.router.post("/commands", response_model=None)(self.submit_operation)
        self.router.post("/seeds/{submission}", response_model=None)(self.register_seed)
        self.router.get("/seeds/{submission}", response_model=None)(self.read_seed)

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
                    day=key.as_of_date,
                    state=t.phase,
                    version=t.task_instance_version,
                    submission=t.source.submission_id,
                    current=t is self.engine.tasks[key],
                    busy=key in reserved,
                    active=t.active_id,
                    execution=t.attempts[-1],
                    dispatched=self.engine.executions[t.attempts[-1]].dispatched_at is not None,
                )
                for key, versions in self.engine.versions.items()
                for t in versions
                if t.spec.task_id == "seeder" and t.source
            ],
        )

    async def register_seed(
        self, submission: str, request: Request, expected: int = -1, source: str = ""
    ) -> dict[str, object]:
        """Commit a resolved production batch once through the trusted desk.

        :param submission: Stable identifier of one seed request.
        :param request: Authenticated Management connection with a frozen batch.
        :param expected: Confirmed same-date version, or -1 for a new date.
        :param source: Runtime identity observed before confirmation.
        :returns: Latest receipts and runtime identity.
        :raises ValueError: The document or execution command is invalid.
        :raises ProtocolError: The submission conflicts with a recorded request.
        """
        batch = parse_batch(await request.body())
        if source and source != self.engine.source:
            raise ProtocolError("runtime_changed")
        for spec in batch.tasks:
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

    async def check_peer(self, request: Request) -> None:
        """Require a configured management-only credential.

        :param request: Local service request.
        :returns: None.
        :raises ProtocolError: Management is disabled or authentication failed.
        """
        if not self.token:
            raise ProtocolError("management_disabled", 403)
        verify_peer(request, self.token)

    async def read_identity(
        self, task_instance_id: str | None = None, as_of_date: date | None = None
    ) -> dict[str, object]:
        """Resolve the current database before persisting an intent.

        :param task_instance_id: Optional target for owner checks.
        :param as_of_date: Business day of the target.
        :returns: Identity and current frame revision.
        """
        owner = (
            self.engine.operations.find_owner(InstanceKey(task_instance_id, as_of_date))
            if task_instance_id and as_of_date
            else None
        )
        return self.stamp_view(owner=owner)

    async def read_workers(self) -> dict[str, object]:
        """Sample routing health without extending a lease.

        :returns: Configured peers including those that never registered.
        """
        return self.stamp_view(items=[self.read_worker(n) for n in self.names])

    async def list_instances(
        self,
        as_of_date: date | None = None,
        group: str | None = None,
        state: TaskState | None = None,
        offset: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=200),
    ) -> dict[str, object]:
        """Filter before slicing the stable business order.

        :param as_of_date: Optional business day.
        :param group: Rendered group identity.
        :param state: Logical state.
        :param offset: Number of matches to skip.
        :param limit: Requested page size.
        :returns: A bounded page and total matching rows.
        """
        rows = [
            v
            for k, v in sorted(self.engine.tasks.items())
            if (not as_of_date or k.as_of_date == as_of_date)
            and (not group or v.source and group == v.source.task_group_id)
            and (not state or v.state == state)
        ]
        return self.stamp_view(
            total=len(rows), items=[self.read_instance(t) for t in rows[offset : offset + limit]]
        )

    async def get_instance(self, task_instance_id: str, as_of_date: date) -> dict[str, object]:
        """Fetch the current definition and best result for one date.

        :param task_instance_id: Rendered identity.
        :param as_of_date: Logical business date.
        :returns: Instance projection.
        :raises ProtocolError: No such instance exists.
        """
        task = self.engine.tasks.get(InstanceKey(task_instance_id, as_of_date))
        if not task:
            raise ProtocolError("unknown_instance", 404)
        return self.stamp_view(**self.read_instance(task))

    async def list_executions(self, task_instance_id: str, as_of_date: date) -> dict[str, object]:
        """List original attempts across every definition version.

        :param task_instance_id: Rendered identity.
        :param as_of_date: Business date.
        :returns: Attempt history in creation order.
        """
        versions = self.engine.versions.get(InstanceKey(task_instance_id, as_of_date), [])
        return self.stamp_view(
            items=[self.read_execution(eid) for task in versions for eid in task.attempts]
        )

    async def get_execution(self, eid: int) -> dict[str, object]:
        """Read a single attempt.

        :param eid: Attempt number.
        :returns: Original evidence and current logical state.
        :raises ProtocolError: Attempt does not exist.
        """
        return self.stamp_view(**self.read_execution(eid))

    async def get_receipt(self, request_id: str, principal: str, source: str) -> dict[str, object]:
        """Resolve an uncertain delivery against its original runtime only.

        :param request_id: Client request identifier.
        :param principal: Original authenticated principal.
        :param source: Expected database.
        :returns: Original decision, absent if not processed, plus current execution facts.
        :raises ProtocolError: Runtime identity changed.
        """
        if source != self.engine.source:
            raise ProtocolError("runtime_changed")
        receipt = self.engine.operations.find_receipt(principal, request_id)
        eid = receipt.get("execution_id") if receipt else None
        return self.stamp_view(
            receipt=receipt, execution=self.read_execution(eid) if isinstance(eid, int) else None
        )

    async def submit_operation(self, request: Request) -> dict[str, object]:
        """Apply one authenticated request without yielding between lookup and commit.

        :param request: Private service envelope.
        :returns: Durable original decision, including business rejection.
        :raises ProtocolError: Wrong runtime, owner, identity or retry content.
        :raises ValueError: The command fails validation.
        :raises sqlite3.Error: The frame and receipt rolled back together.
        """
        command = OperatorCommand.model_validate_json(
            await request.body(), strict=True, extra="forbid"
        )
        engine = self.engine
        if command.source != engine.source:
            raise ProtocolError("runtime_changed")
        key = command.get_key()
        owner = engine.operations.find_owner(key)
        if owner and owner != command.principal and not command.admin:
            raise ProtocolError("temporary_owner_required", 403)
        pair = (command.principal, command.request_id)
        prior = engine.operations.find_receipt(*pair, command)
        if prior:
            return prior
        event: TaskControl | SeedBatch
        if command.control:
            event = TaskControl(key, command.control.action, command.control.expected_version)
        else:
            assert command.temporary
            if key in engine.tasks:
                raise ProtocolError("temporary_identity_conflict")
            spec = command.temporary.freeze_task(command.identity)
            event = SeedBatch(
                1,
                command.identity,
                key.as_of_date,
                "temporary",
                "temporary",
                "temporary",
                (),
                (spec,),
            )
        engine.commit_inputs(datetime.now(UTC), event, operation=command)
        receipt = engine.operations.find_receipt(*pair)
        assert receipt
        return receipt
