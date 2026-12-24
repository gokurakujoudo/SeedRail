"""Expose manual and Worker-initiated seeding through one protected submission path."""

import asyncio
from typing import Any

import httpx
from fastapi import FastAPI, Request
from seedrail_contracts.rpc_transport import ProtocolError

from ..config.config_models import ManagementSettings
from ..config.config_rules import check_source
from ..config.config_service import ConfigService
from ..config.preview_runner import run_preview
from .seed_delivery import SeedDelivery
from .seed_inputs import MainSelection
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
        app.post("/v1/seeders/publish")(self.publish_main)
        app.get("/v1/seeders/fields")(self.read_fields)

    async def read_fields(self, request: Request, template: str, version: str) -> dict[str, Any]:
        """Read only parameter declarations for the selected active version.

        :param request: Manual operator identity.
        :param template: Selected template identifier.
        :param version: Expected active version.
        :returns: Parameter types and defaults without program text.
        :raises ProtocolError: The snapshot is unavailable or not allowed.
        """
        user = self.config.sessions.check_request(request)
        user.require_access("seed")
        row = read_publication(self.db, template)
        if not row or row["version"] != version:
            raise ProtocolError("inactive_group")
        result = await asyncio.to_thread(
            run_preview, template=template, source=check_source(row["source"])
        )
        self.config.verify_user(request, user)
        return result

    async def list_series(self, request: Request) -> dict[str, Any]:
        """Separate operational data from template publication rights.

        :param request: Session or API identity.
        :returns: Published selectors and authorized runtime history.
        :raises ProtocolError: Missing grants or Scheduler is offline.
        """
        user = self.config.sessions.check_request(request)
        groups = []
        source = ""
        if user.allows_access("view") or user.allows_access("seed"):
            runtime = await self.delivery.read_runtime()
            source = runtime["source"]
            groups = collect_series(self.db, runtime["items"])
            for group in groups:
                if not read_publication(self.db, group["template"]):
                    group["status"] = "inactive"
        else:
            user.require_access("config_merge")
        self.config.verify_user(request, user)
        return dict(templates=list_templates(self.db), groups=groups, source=source)

    async def publish_main(self, request: Request) -> dict[str, Any]:
        """Enable the current main or deactivate all future dates.

        :param request: Group, observed main and requested publication state.
        :returns: New activation flag.
        :raises ProtocolError: Merge permission, source or head check failed.
        :raises ValueError: Invalid selection.
        """
        user = self.config.sessions.check_request(request)
        user.require_access("config_merge")
        item = MainSelection.model_validate_json(await request.body())
        async with self.lock:
            self.config.verify_user(request, user)
            with self.db:
                select_main(self.db, item.template, item.head, item.active)
                self.store.write_event(
                    user.principal,
                    "seed_publish",
                    "active" if item.active else "inactive",
                    context=item.model_dump_json(),
                )
        return dict(active=item.active)
