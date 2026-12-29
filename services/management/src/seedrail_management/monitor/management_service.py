"""Offer authenticated business queries, temporary commands and operator controls."""

import json
from pathlib import Path
from urllib.parse import urlencode

import httpx
from fastapi import Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from seedrail_contracts.management_messages import OperatorCommand
from seedrail_contracts.rpc_transport import ProtocolError, make_server
from seedrail_contracts.seed_batches import collect_fields
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from ..config.config_service import ConfigService
from ..identity.access_store import AccessStore, DeskIdentity, ManagementSettings
from ..identity.account_admin import mount_accounts
from ..seeding.seed_service import SeedService
from .action_inputs import ActionInput
from .browser_requests import BrowserRequests
from .grid_forecast import enrich_grid
from .grid_registrations import derive_reference
from .overview_service import enrich_overview
from .recovery_actions import route_recovery


async def secure_response(request: Request, call_next: RequestResponseEndpoint) -> Response:
    """Prevent credential-bearing data from being cached or framed.

    :param request: Local browser or automation request.
    :param call_next: Management endpoint.
    :returns: Original response with browser protections.
    """
    response = await call_next(request)
    response.headers.update(
        {
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; object-src 'none'",
        }
    )
    return response


class ManagementService(BrowserRequests):
    """Expose only the public operations of the monitor."""

    def __init__(
        self, store: AccessStore, config: ManagementSettings, client: httpx.AsyncClient
    ) -> None:
        """Register an explicit allowlist of endpoints.

        :param store: Identity and audit journal.
        :param config: Local service settings.
        :param client: Scheduler transport.
        :returns: None.
        """
        super().__init__(store, config, client)
        self.app = make_server()
        self.sessions.mount_routes(self.app)
        mount_accounts(self.app, self.sessions)
        self.config_service = ConfigService(self.app, store, self.sessions)
        self.config_service.impact_reader = self.call_scheduler
        self.seed_service = SeedService(self.app, self.config_service, config, client)
        self.app.middleware("http")(secure_response)
        for path in (
            "cascades",
            "instances",
            "grid",
            "overview",
            "instances/detail",
            "workers",
            "executions",
            "executions/{eid:int}",
            "executions/{eid:int}/dispatch",
            "executions/{eid:int}/logs",
            "audit",
            "operations/{request_id}",
            "operations",
            "temporary-tasks/previews/{preview}",
        ):
            self.app.get("/v1/" + path, response_model=None)(self.handle_request)
        for path in (
            "operations",
            "cascades/preview",
            "cascades/run",
            "temporary-tasks",
            "temporary-tasks/preview",
            "temporary-tasks/previews/{preview}/confirm",
            "operations/{request_id}/reconfirm",
        ):
            self.app.post("/v1/" + path, response_model=None)(self.handle_request)

        static = Path(__file__).resolve().parents[1] / "web_static"
        if static.is_dir():
            self.app.mount("/", StaticFiles(directory=static, html=True), name="monitor")

    async def run_cycle(self) -> None:
        """Recover interrupted checks alongside normal receipt polling.

        :returns: None.
        :raises sqlite3.Error: The review journal could not be read.
        """
        await super().run_cycle()
        pending = "SELECT 1 FROM review_checks WHERE status='pending' LIMIT 1"
        if not self.config_service.checks.lock.locked() and self.db.execute(pending).fetchone():
            await self.config_service.checks.finish_checks()

    async def handle_request(self, request: Request) -> dict[str, object] | JSONResponse:
        """Authenticate before reading input and audit refusals without echoing secrets.

        :param request: User HTTP request.
        :returns: Sanitized query, preview or durable response.
        :raises ProtocolError: Unauthorized or rejected call.
        :raises ValueError: The input is invalid.
        :raises sqlite3.Error: The local journal could not persist the request.
        """
        actor = None
        route = request.scope["route"].path
        context: dict[str, str] = {}
        try:
            user = self.sessions.check_request(request)
            actor = user.principal
            if request.method == "GET":
                result = await self.read_resource(user, request)
                if self.sessions.check_request(request) != user:
                    raise ProtocolError("grants_changed", 403)
                return result
            body = await request.body()
            json.loads(body, object_pairs_hook=collect_fields)
            user = self.sessions.check_request(request)
            if route.startswith("/v1/cascades/"):
                return await route_recovery(self, request, user, body)
            if route.endswith("/preview"):
                return self.save_preview(user, body)
            item = self.resolve_input(user, request, body)
            if isinstance(item, ActionInput):
                route = item.action
                context = dict(
                    task_instance_id=item.key.task_instance_id,
                    as_of_date=item.key.as_of_date.isoformat(),
                )
            context["request_id"] = item.request_id
            decision = await self.submit_action(user, item, request)
            if self.sessions.check_request(request) != user:
                raise ProtocolError("grants_changed", 403)
            return decision
        except (ProtocolError, ValueError) as error:
            with self.db:
                self.store.write_event(
                    actor,
                    route,
                    error.code if isinstance(error, ProtocolError) else "invalid_input",
                    request_id=context.get("request_id"),
                    task_instance_id=context.get("task_instance_id"),
                    as_of_date=context.get("as_of_date"),
                )
            if isinstance(error, ValidationError):
                fields = [
                    list(e["loc"]) for e in error.errors(include_input=False, include_context=False)
                ]
                return JSONResponse(
                    {
                        "code": "invalid_input",
                        "fields": fields,
                        "detail": "Check the indicated fields before submitting.",
                    },
                    status_code=422,
                )
            raise

    def read_audit(self, request: Request) -> dict[str, object]:
        """Filter only explicitly indexed, non-secret business fields.

        :param request: Authorized query.
        :returns: Recent matching activity with a stable cursor.
        :raises ValueError: Invalid cursor.
        """
        filters = ("principal", "request_id", "task_instance_id", "as_of_date", "execution_id")
        args = request.query_params
        fields = [key for key in filters if key in args]
        where = "".join(f" AND {key}=?" for key in fields)
        values: list[str | int] = [args[k] for k in fields]
        if "execution_number" in args:
            where += " AND execution_number=?"
            values.append(int(args["execution_number"]))
        rows = self.db.execute(
            """SELECT * FROM (
                SELECT a.*, (
                    SELECT json_extract(r.receipt,'$.execution_number')
                    FROM requests r WHERE r.actor=a.principal AND r.id=a.request_id
                    AND json_extract(r.receipt,'$.execution_id')=a.execution_id
                ) AS execution_number FROM audit_events a
            ) WHERE seq<?"""
            + where
            + " ORDER BY seq DESC LIMIT 100",
            (int(args.get("before", str(2**63 - 1))), *values),
        )
        return dict(items=[dict(row) for row in rows])

    async def read_resource(self, user: DeskIdentity, request: Request) -> dict[str, object]:
        """Keep raw log authorization separate from status and history queries.

        :param user: Request principal.
        :param request: Validated route.
        :returns: Read-only public resource.
        :raises ProtocolError: Denied access, unavailable operation or upstream failure.
        :raises ValueError: A range or filter is invalid.
        """
        path = request.scope["route"].path.removeprefix("/v1/")
        if path == "cascades":
            return await route_recovery(self, request, user)
        if path == "operations":
            if request_id := request.query_params.get("request_id"):
                await self.seed_service.delivery.reconcile_request(user, request_id)
            return await self.list_requests(user, request)
        if "preview" in request.path_params:
            return self.read_snapshot(user, request.path_params["preview"])
        if path == "audit":
            user.require_access("audit")
            return self.read_audit(request)
        if "request_id" in request.path_params:
            row = self.db.execute(
                "SELECT command,receipt FROM requests WHERE actor=? AND id=?",
                (user.principal, request.path_params["request_id"]),
            ).fetchone()
            if not row:
                raise ProtocolError("unknown_operation", 404)
            cmd = OperatorCommand.model_validate_json(row[0])
            user.require_access("read_temporary" if cmd.one_off else "read_formal", cmd.scope)
            if row[1] and "frame" not in (saved := json.loads(row[1])):
                return dict(saved)
            result = await self.lookup_request(cmd)
            result["can_reconfirm"] = result.get(
                "status"
            ) == "confirmation_required" and user.allows_access(
                "one_off_task_execute" if cmd.one_off else "task_execute", cmd.scope
            )
            return result
        params = dict(request.query_params)
        access = json.dumps(
            {
                r: sorted(user.allowed_folders(r))
                for r in (
                    "task_group_config_view",
                    "task_view",
                    "task_execute",
                    "read_temporary",
                    "read_formal",
                    "one_off_task_execute",
                )
            }
        )
        if path.endswith("/logs"):
            if not user.allows_access("read_temporary"):
                user.require_access("read_formal")
            stream = params.get("stream")
            if stream not in ("stdout", "stderr"):
                raise ProtocolError("invalid_stream", 422)
            offset = int(params.get("offset", "0"))
            limit = int(params.get("limit", "65536"))
            if offset < 0 or not 1 <= limit <= 262144:
                raise ProtocolError("invalid_range", 422)
            query = urlencode(dict(access=access))
            authorized = await self.call_scheduler(
                f"executions/{request.path_params['eid']}?{query}"
            )
            if self.sessions.check_request(request) != user:
                raise ProtocolError("grants_changed", 403)
            if "source" in params and params["source"] != authorized["source"]:
                raise ProtocolError("runtime_changed")
            params["source"] = str(authorized["source"])
            with self.db:
                self.store.write_event(
                    user.principal,
                    "read_logs",
                    "authorized",
                    execution_id=request.path_params["eid"],
                    context=f"{stream} offset={offset} limit={limit}",
                )
        else:
            if not user.allows_access("read_temporary"):
                user.require_access("task_view")
            params["access"] = access
        if "eid" in request.path_params:
            path = path.replace("{eid:int}", str(request.path_params["eid"]))
        result = await self.call_scheduler(path + "?" + urlencode(params))
        if path == "grid":
            await enrich_grid(self.db, user, result, params, self.seed_service.delivery)
        if path.endswith("/dispatch"):
            result["access_stamp"] = derive_reference(user.principal, access)
        if path == "overview":
            enrich_overview(self.db, user, result)
        return result
