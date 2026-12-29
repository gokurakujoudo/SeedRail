"""Expose manual and Worker-initiated seeding through one protected submission path."""

import asyncio
import json
from hashlib import sha256
from typing import Any

import httpx
from fastapi import FastAPI, Request
from lclang.config import ConfigDefinition, parse_config
from seedrail_contracts.rpc_transport import ProtocolError, send_message
from seedrail_contracts.seed_batches import collect_fields
from seedrail_contracts.seed_graph import SeedGraph

from ..config.calendar_sources import read_calendars, verify_calendars
from ..config.calendar_visibility import restrict_calendars
from ..config.config_models import ManagementSettings
from ..config.config_rules import check_disabled, check_source
from ..config.config_service import ConfigService
from ..config.preview_runner import read_schema, run_preview
from ..identity.folder_access import APPROVE, EXECUTE, folder_path, template_path
from .history_visibility import restrict_receipt
from .registration_scope import bind_origin, check_series, verify_origin
from .seed_delivery import SeedDelivery
from .seed_inputs import MainSelection, SeedSelection
from .seed_preview import inspect_successor
from .seed_registry import collect_series, list_templates, read_publication, select_main


class SeedViews:
    """Provide authorized publication controls and read-only information."""

    def __init__(
        self,
        app: FastAPI,
        config: ConfigService,
        settings: ManagementSettings,
        client: httpx.AsyncClient,
    ) -> None:
        """Mount runtime queries and publication routes.

        :param app: Management server.
        :param config: Template library.
        :param settings: Local endpoints.
        :param client: Host transport.
        :returns: None.
        :raises sqlite3.Error: The journal cannot be initialized.
        """
        self.config = config
        self.db = config.library.db
        self.store = config.library.store
        self.delivery = SeedDelivery(self.db, client, settings.scheduler)
        self.lock = asyncio.Lock()
        app.get("/v1/seeders")(self.list_series)
        app.get("/v1/seeders/preview")(self.preview_successor)
        app.post("/v1/config/publish")(self.publish_main)
        app.get("/v1/seeders/fields")(self.read_fields)
        app.post("/v1/seeders/graph")(self.preview_graph)

    async def preview_graph(self, request: Request) -> dict[str, Any]:
        """Inspect the proposed day's dependencies and visible direct consumers.

        :param request: Active version, requested date and exact input bindings.
        :returns: Authorized task identifiers and edges without command fields.
        :raises ProtocolError: A source changed, inputs failed or the service is offline.
        :raises ValueError: Invalid request body or repeated fields.
        """
        user = self.config.sessions.check_request(request)
        user.require_access(EXECUTE)
        body = check_source((await request.body()).decode())
        item = SeedSelection.model_validate(json.loads(body, object_pairs_hook=collect_fields))
        scope = template_path(self.db, item.template)
        user.require_access(EXECUTE, scope)
        item = bind_origin(self.db, item, scope)
        row = read_publication(self.db, item.template)
        if not row or row["version"] != item.version or check_disabled(row["source"]):
            raise ProtocolError("inactive_group")
        source = check_source(row["source"])
        # A plain groups.X(...).task reference already fixes its business date.
        # Only calendar lookups need other templates in the private interpreter.
        calendars = read_calendars(self.db) if source.count("business_calendar") > 1 else {}
        report = await asyncio.to_thread(
            run_preview,
            template=item.template,
            source=source,
            day=str(item.day),
            parameters=item.parameters,
            expressions=item.expressions,
            publications=calendars,
            graph_only=True,
        )
        if "error" in report:
            raise ProtocolError(report["error"], 422)
        check_series(item, report)
        query = SeedGraph(
            group=report["group"],
            day=item.day,
            parents=report["parents"],
            grants=tuple(sorted(user.allowed_folders("task_view"))),
        )
        try:
            reply = await send_message(
                self.delivery.client, self.delivery.peer, "management/seed-graph", query
            )
        except httpx.HTTPError as exc:
            raise ProtocolError("scheduler_unavailable", 503) from exc
        self.config.verify_user(request, user)
        if row != read_publication(self.db, item.template) or scope != template_path(
            self.db, item.template
        ):
            raise ProtocolError("main_changed")
        verify_calendars(self.db, [report])
        graph = dict(reply.json(), incomplete=report["incomplete"])
        verify_origin(self.db, item, scope, graph["source"])
        return graph

    async def preview_successor(
        self, request: Request, execution_id: int, source: str
    ) -> dict[str, Any]:
        """Read a forecast or the exact delivery associated with a Seeder attempt.

        :param request: Authenticated observation.
        :param execution_id: Pinned Scheduler attempt.
        :param source: Expected runtime identity.
        :returns: Forecast or historical record.
        :raises ProtocolError: Attempt unavailable, stale or unauthorized.
        """
        user = self.config.sessions.check_request(request)
        user.require_access("read_formal")
        result = await inspect_successor(self.delivery, user, execution_id, source)
        self.config.verify_user(request, user)
        return result

    async def read_fields(
        self, request: Request, template: str, version: str, names_only: bool = False
    ) -> dict[str, Any]:
        """Read only parameter declarations for the selected active version.

        :param request: Manual operator identity.
        :param template: Selected template identifier.
        :param version: Expected active version.
        :param names_only: A locked replay only needs the declared task names.
        :returns: Parameter types and defaults without program text.
        :raises ProtocolError: The snapshot is unavailable or not allowed.
        """
        user = self.config.sessions.check_request(request)
        user.require_access(EXECUTE, template_path(self.db, template))
        row = read_publication(self.db, template)
        if not row or row["version"] != version:
            raise ProtocolError("inactive_group")
        source = check_source(row["source"])
        if names_only:
            # Replays restore exact inputs from the journal. Reading section names
            # involves no expression evaluation or interpreter startup.
            names = dict.fromkeys(
                field.name.split(".")[1]
                for field in parse_config(source.removeprefix("\ufeff")).declarations
                if isinstance(field, ConfigDefinition) and field.name.startswith("tasks.")
            )
            return dict(enabled=not check_disabled(source), task_names=[*names, "seeder"])
        result = await asyncio.to_thread(read_schema, template, source)
        self.config.verify_user(request, user)
        user.require_access(EXECUTE, template_path(self.db, template))
        if row != read_publication(self.db, template):
            raise ProtocolError("main_changed")
        return result

    async def list_series(self, request: Request) -> dict[str, Any]:
        """Separate operational data from template publication rights.

        :param request: Session or API identity.
        :returns: Published selectors and authorized runtime history.
        :raises ProtocolError: Missing grants or Scheduler is offline.
        """
        user = self.config.sessions.check_request(request)
        user.require_access("read_formal")
        readers = user.allowed_folders("read_formal")
        runtime = await self.delivery.read_runtime(readers)
        source = runtime["source"]
        groups = collect_series(self.db, runtime["items"], readers, runtime_source=source)
        templates = [
            dict(
                t,
                can_run=not t["disabled"]
                and user.allows_access(EXECUTE, folder_path(self.db, t["folder_id"])),
                can_read=user.allows_access(
                    "task_group_config_view", folder_path(self.db, t["folder_id"])
                ),
            )
            for t in list_templates(self.db)
            if user.allows_access("read_formal", folder_path(self.db, t["folder_id"]))
        ]
        selectors = {t["template"]: t for t in templates}
        for group in groups:
            for run in group["history"]:
                if "" not in readers:
                    restrict_receipt(run, runtime)
                restrict_calendars(self.db, user, run)
            selected = selectors.get(group["template"])
            if not selected or not selected["version"]:
                group["status"] = "inactive"
            elif selected["disabled"]:
                group["status"] = "disabled"
        self.config.verify_user(request, user)
        return dict(templates=templates, groups=groups, source=source)

    async def publish_main(self, request: Request) -> dict[str, Any]:
        """Enable the current main or deactivate all future dates.

        :param request: Group, observed main and requested publication state.
        :returns: New activation flag.
        :raises ProtocolError: Merge permission, source or head check failed.
        :raises ValueError: Invalid selection.
        """
        user = self.config.sessions.check_request(request)
        item = MainSelection.model_validate_json(await request.body())
        fingerprint = sha256(("publish" + item.model_dump_json()).encode()).hexdigest()
        async with self.lock:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                self.config.verify_user(request, user)
                user.require_access(APPROVE, template_path(self.db, item.template))
                prior = self.config.library.read_receipt(
                    user.principal, item.request_id, fingerprint
                )
                if prior:
                    return prior
                row = self.db.execute(
                    "SELECT sequence FROM publication_revision WHERE template=?", (item.template,)
                ).fetchone()
                if (row[0] if row else 0) != item.sequence:
                    raise ProtocolError("main_changed")
                before = read_publication(self.db, item.template)
                select_main(self.db, item.template, item.head, item.active, item.version)
                result = dict(active=item.active, sequence=item.sequence + 1)
                self.db.execute(
                    "INSERT INTO template_receipts VALUES(?,?,?,?)",
                    (user.principal, item.request_id, fingerprint, json.dumps(result)),
                )
                self.config.library.bind_receipt(
                    user.principal,
                    item.request_id,
                    template_path(self.db, item.template),
                )
                self.store.write_event(
                    user.principal,
                    "seed_publish",
                    "active" if item.active else "inactive",
                    item.request_id,
                    context=json.dumps(
                        dict(item.model_dump(), previous=before["version"] if before else None)
                    ),
                )
        return result

    def record_skip(
        self,
        item: SeedSelection,
        parent: str,
        key: str,
        path: tuple[str, ...],
        official: int | None,
    ) -> None:
        """Record an inactive automatic continuation once for replay and audit.

        :param item: Attempted next business day.
        :param parent: Dispatched Seeder registration.
        :param key: Idempotency key bound to the parent execution.
        :param path: Current template ancestry.
        :param official: Disabled published version when present.
        :returns: None.
        :raises sqlite3.Error: The journal could not store the skip.
        """
        with self.db:
            skipped = dict(
                template=item.template,
                scope=path,
                day=str(item.day),
                parent_execution=int(item.request_id),
                reason="inactive_group",
                official=official,
            )
            self.db.execute(
                "INSERT INTO continuation_skips VALUES(?,?)", (key, json.dumps(skipped))
            )
            self.db.execute(
                "UPDATE seed_runs SET info=json_set(info,'$.reason','inactive_group') WHERE id=?",
                (parent,),
            )
            self.store.write_event(
                None,
                "seed_advance",
                "skipped",
                parent,
                as_of_date=str(item.day),
                context="inactive_group",
            )
