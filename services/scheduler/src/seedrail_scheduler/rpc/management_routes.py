"""Expose private, read-only projections and serialized Management commands."""

from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, Depends, Query, Request
from seedrail_contracts.historical_seeds import HistoricalRequest
from seedrail_contracts.management_messages import OperatorCommand
from seedrail_contracts.rpc_messages import SchedulerSettings
from seedrail_contracts.rpc_transport import ProtocolError, verify_peer
from seedrail_contracts.seed_batches import SeedBatch
from seedrail_contracts.task_definitions import InstanceKey, TaskState
from seedrail_scheduler.domain.execution_records import TaskControl

from .dispatch_queries import DispatchQueries
from .history_registration import register_window
from .instance_tree import group_instances
from .overview_queries import OverviewRoutes
from .recovery_routes import RecoveryRoutes
from .repair_sources import check_repair
from .runtime_access import RuntimeAccess
from .seed_routes import SeedRoutes
from .template_impact import ImpactRoutes
from .worker_activity import read_activity
from .worker_sessions import WorkerSessions


class ManagementRoutes(SeedRoutes):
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
        recovery = RecoveryRoutes(driver.engine)
        self.router.get("/cascades", response_model=None)(recovery.list_cascades)
        self.router.post("/cascades", response_model=None)(recovery.submit_cascade)
        self.router.post("/history", response_model=None)(self.process_history)
        self.router.post("/forecast", response_model=None)(self.forecast_seed)
        self.router.post("/seed-graph", response_model=None)(self.inspect_graph)
        self.router.get("/grid", response_model=None)(self.read_grid)
        self.router.post("/grid/resolve", response_model=None)(self.read_grid)
        self.router.get("/seeders", response_model=None)(self.list_seeders)
        self.router.get("/identity", response_model=None)(self.read_identity)
        self.router.get("/workers", response_model=None)(self.read_workers)
        self.router.get("/overview", response_model=None)(OverviewRoutes(self).read_overview)
        self.router.get("/template-impact", response_model=None)(ImpactRoutes(self).read_impact)
        self.router.get("/instances", response_model=None)(self.list_instances)
        self.router.get("/instances/detail", response_model=None)(self.get_instance)
        self.router.get("/executions", response_model=None)(self.list_executions)
        self.router.get("/executions/{eid}", response_model=None)(self.get_execution)
        self.router.get("/executions/{eid}/dispatch", response_model=None)(
            DispatchQueries(self).read_dispatch
        )
        self.router.get("/receipts/{request_id}", response_model=None)(self.get_receipt)
        self.router.post("/commands", response_model=None)(self.submit_operation)
        self.router.post("/seeds/{submission}", response_model=None)(self.register_seed)
        self.router.get("/seeds/{submission}", response_model=None)(self.read_seed)

    async def process_history(self, request: Request) -> dict[str, object]:
        """Compare or commit an entire selection as one frame.

        :param request: Private message from the Management journal.
        :returns: Confirmable plan or submitted days.
        :raises ValueError: Invalid envelope or task.
        :raises ProtocolError: Invalid observation or selection.
        """
        return register_window(
            self, HistoricalRequest.model_validate_json(await request.body(), strict=True)
        )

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
        task = (
            self.engine.tasks.get(InstanceKey(task_instance_id, as_of_date))
            if task_instance_id and as_of_date
            else None
        )
        return self.stamp_view(
            owner=owner, scope=task.source.scope if task and task.source else ("",)
        )

    async def read_workers(
        self, access: str, name: str = "", offset: int = Query(0, ge=0)
    ) -> dict[str, object]:
        """Sample only visible assignments without extending a lease.

        :param access: Verified directory grants.
        :param name: Optional node selected for inspection.
        :param offset: Number of visible historical assignments to skip.
        :returns: Worker summary and optionally current and historical rows.
        """
        return read_activity(self, RuntimeAccess(self, access), name, offset)

    async def list_instances(
        self,
        access: str,
        as_of_date: date | None = None,
        group: str | None = None,
        state: TaskState | None = None,
        offset: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=200),
        start: date | None = None,
        end: date | None = None,
        tree: bool = False,
    ) -> dict[str, object]:
        """Filter before slicing the stable business order.

        :param access: Verified Management access.
        :param as_of_date: Optional business day.
        :param group: Rendered group identity.
        :param state: Logical state.
        :param offset: Matching instances, or groups in tree mode, to skip.
        :param limit: Maximum instances, or groups in tree mode, to return.
        :param start: First included business date.
        :param end: Last included business date.
        :param tree: Request compact rows with group-level pagination.
        :returns: A bounded page and total matching rows.
        :raises ProtocolError: The end date precedes the start date.
        """
        if start and end and end < start:
            raise ProtocolError("invalid_range", 422)
        reader = RuntimeAccess(self, access)
        rows = [
            v
            for k, v in sorted(self.engine.tasks.items())
            if (not as_of_date or k.as_of_date == as_of_date)
            and (not start or k.as_of_date >= start)
            and (not end or k.as_of_date <= end)
            and (not group or v.source and group == v.source.task_group_id)
            and (not state or v.state == state)
            and reader.permits_task(v)
        ]
        if tree:
            return group_instances(reader, rows, offset, limit)
        return self.stamp_view(
            total=len(rows), items=[reader.read_task(t) for t in rows[offset : offset + limit]]
        )

    async def get_instance(
        self, task_instance_id: str, as_of_date: date, access: str
    ) -> dict[str, object]:
        """Fetch the active definition and latest execution status for one date.

        :param access: Verified Management access.
        :param task_instance_id: Rendered identity.
        :param as_of_date: Logical business date.
        :returns: Instance projection.
        :raises ProtocolError: No such instance exists.
        """
        task = self.engine.tasks.get(InstanceKey(task_instance_id, as_of_date))
        if not task:
            raise ProtocolError("unknown_instance", 404)
        return self.stamp_view(**RuntimeAccess(self, access).read_task(task, detail=True))

    async def list_executions(
        self, task_instance_id: str, as_of_date: date, access: str
    ) -> dict[str, object]:
        """List original attempts across every definition version.

        :param access: Verified Management access.
        :param task_instance_id: Rendered identity.
        :param as_of_date: Business date.
        :returns: Attempt history in creation order.
        """
        versions = self.engine.versions.get(InstanceKey(task_instance_id, as_of_date), [])
        reader = RuntimeAccess(self, access)
        return self.stamp_view(
            items=[
                reader.read_attempt(eid)
                for task in versions
                if reader.permits_task(task, True)
                for eid in task.attempts
            ]
        )

    async def get_execution(self, eid: int, access: str) -> dict[str, object]:
        """Read a single attempt.

        :param access: Verified Management access.
        :param eid: Attempt number.
        :returns: Original evidence and current logical state.
        :raises ProtocolError: Attempt does not exist.
        """
        return self.stamp_view(**RuntimeAccess(self, access).read_attempt(eid))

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
        execution = self.read_execution(eid) if isinstance(eid, int) else None
        if execution:
            # A receipt tracks one attempt. Its replacement may belong to another folder.
            execution.pop("instance_state")
            execution.pop("inputs")
        return self.stamp_view(receipt=receipt, execution=execution)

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
        current = engine.tasks.get(key)
        if command.control and (
            command.one_off != (owner is not None)
            or command.scope != (current.source.scope if current and current.source else ("",))
        ):
            raise ProtocolError("scope_changed", 403)
        pair = (command.principal, command.request_id)
        prior = engine.operations.find_receipt(*pair, command)
        if prior:
            return prior
        accepted_at = datetime.now(UTC)
        event: TaskControl | SeedBatch
        if command.control:
            event = TaskControl(
                key,
                command.control.action,
                command.control.expected_version,
                priority=command.control.priority,
                guarded_binding=command.control.guarded_binding,
                reason=command.control.reason,
                principal=command.principal,
                expected_execution_id=command.control.expected_execution_id,
                expected_state=command.control.expected_state,
                expected_correction=command.control.expected_correction,
            )
        else:
            assert command.temporary
            if key in engine.tasks or engine.has_pending_key(key):
                raise ProtocolError("temporary_identity_conflict")
            if command.temporary.repair:
                # A wake-up can dispatch the source between preview and confirmation.
                engine.advance_before(accepted_at + timedelta(microseconds=1))
                check_repair(engine, command.temporary.repair, command.scope)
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
                scope=command.scope,
            )
        engine.commit_inputs(accepted_at, event, operation=command)
        receipt = engine.operations.find_receipt(*pair)
        assert receipt
        return receipt
