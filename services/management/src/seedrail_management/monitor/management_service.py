"""Offer authenticated business queries, temporary commands and operator controls."""

import json
from typing import Any, cast
from urllib.parse import urlencode

import httpx
from fastapi import Request
from seedrail_contracts.management_messages import OperatorCommand
from seedrail_contracts.rpc_transport import ProtocolError, make_server
from seedrail_contracts.seed_batches import collect_fields

from ..identity.access_store import (
    AccessStore,
    DeskIdentity,
    ManagementSettings,
)
from .action_inputs import ActionInput, PreviewConfirmation
from .desk_actions import RIGHTS, DeskActions


class ManagementService(DeskActions):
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
        for path in (
            "instances",
            "instances/detail",
            "workers",
            "executions",
            "executions/{eid:int}",
            "executions/{eid:int}/logs",
            "audit",
            "operations/{request_id}",
        ):
            self.app.get("/v1/" + path, response_model=None)(self.handle_request)
        for path in ("operations", "temporary-tasks", "temporary-tasks/preview"):
            self.app.post("/v1/" + path, response_model=None)(self.handle_request)

    async def handle_request(self, request: Request) -> dict[str, object]:
        """Authenticate before reading input and audit refusals without echoing secrets.

        :param request: User HTTP request.
        :returns: Sanitized query, preview or durable response.
        :raises ProtocolError: Unauthorized or rejected call.
        :raises ValueError: The input is invalid.
        :raises sqlite3.Error: The local journal could not persist the request.
        """
        header = request.headers.get("authorization", "")
        actor = None
        route = request.scope["route"].path
        context: dict[str, str] = {}
        try:
            user = self.store.check_identity(header)
            actor = user.principal
            if request.method == "GET":
                return await self.read_resource(user, request)
            body = await request.body()
            json.loads(body, object_pairs_hook=collect_fields)
            user = self.store.check_identity(header)
            if route.endswith("/preview"):
                return self.save_preview(user, body)
            item: ActionInput | PreviewConfirmation
            if route.endswith("/operations"):
                item = ActionInput.model_validate_json(body, strict=True, extra="forbid")
                route = item.action
                context = dict(
                    task_instance_id=item.key.task_instance_id,
                    as_of_date=item.key.as_of_date.isoformat(),
                )
            else:
                item = PreviewConfirmation.model_validate_json(body, strict=True, extra="forbid")
            context["request_id"] = item.request_id
            return await self.submit_action(user, item, header)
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
        rows = self.db.execute(
            "SELECT * FROM audit_events WHERE seq<?" + where + " ORDER BY seq DESC LIMIT 100",
            (int(args.get("before", str(2**63 - 1))), *(args[k] for k in fields)),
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
            if row[1] and "frame" not in (saved := json.loads(row[1])):
                return dict(saved)
            return await self.lookup_request(OperatorCommand.model_validate_json(row[0]))
        params = request.query_params
        if path.endswith("/logs"):
            user.require_access("logs")
            stream = params.get("stream")
            if stream not in ("stdout", "stderr"):
                raise ProtocolError("invalid_stream", 422)
            offset = int(params.get("offset", "0"))
            limit = int(params.get("limit", "65536"))
            if offset < 0 or not 1 <= limit <= 262144:
                raise ProtocolError("invalid_range", 422)
            with self.db:
                self.store.write_event(
                    user.principal,
                    "read_logs",
                    "authorized",
                    execution_id=request.path_params["eid"],
                    context=f"{stream} offset={offset} limit={limit}",
                )
        else:
            user.require_access("view")
        if "eid" in request.path_params:
            path = path.replace("{eid:int}", str(request.path_params["eid"]))
        result = await self.call_scheduler(path + "?" + urlencode(params))
        if path.startswith("instances"):
            rows = result.get("items", [result])
            assert isinstance(rows, list)
            for row in cast(list[dict[str, Any]], rows):
                allowed = row["owner"] in (None, user.principal) or "admin" in user.rights
                row["actions"] = [
                    x
                    for x in row["actions"]
                    if allowed and user.allows_access(RIGHTS.get(x, "operate"))
                ]
        return result
