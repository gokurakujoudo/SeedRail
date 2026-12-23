"""Serve single-template version operations without contacting production services."""

import asyncio
import json
from typing import Any

from fastapi import FastAPI, Request
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.seed_batches import collect_fields

from ..identity.access_store import AccessStore, DeskIdentity
from ..identity.web_sessions import WebSessions
from .config_models import ConfigRequest
from .config_rules import check_content, check_name, check_source
from .folder_store import FOLDER_ACTIONS
from .preview_runner import run_preview
from .template_store import TemplateStore

EDIT_ACTIONS = ("create_template", "save", "save_as", "delete", *FOLDER_ACTIONS)


class ConfigService:
    """Authorize version reads and edits separately from runtime monitoring."""

    def __init__(self, app: FastAPI, store: AccessStore, sessions: WebSessions):
        """Expose only the supported local library routes.

        :param app: Management HTTP host.
        :param store: Shared audit database.
        :param sessions: Web or bearer authentication.
        :returns: None.
        """
        self.library = TemplateStore(store)
        self.sessions = sessions
        for action in (
            "status",
            "read",
            "check",
            "preview",
            *EDIT_ACTIONS,
            "import",
            "receipt",
        ):
            app.post("/v1/config/" + action)(self.handle_request)

    async def handle_request(self, request: Request) -> dict[str, Any]:
        """Authenticate before parsing source and never log untrusted text.

        :param request: Local configuration request.
        :returns: Metadata, source, receipt or simulated business result.
        :raises ProtocolError: Access, freshness or size checks failed.
        :raises ValueError: Invalid JSON or request fields.
        """
        action = request.url.path.rsplit("/", 1)[-1]
        actor = None
        try:
            user = self.sessions.check_request(request)
            actor = user.principal
            if action == "import":
                user.require_access("admin")
            elif action in EDIT_ACTIONS or action == "receipt":
                user.require_access("config_edit")
            else:
                user.require_access("config_view")
            body = await request.body()
            if len(body) > 2 * 1024 * 1024:
                raise ProtocolError("configuration_too_large", 413)
            item = ConfigRequest.model_validate(json.loads(body, object_pairs_hook=collect_fields))
            check_content(item.model_dump_json())
            self.verify_user(request, user)
            return await self.dispatch_action(request, user, action, item)
        except (ValueError, ProtocolError) as error:
            with self.library.db:
                self.library.store.write_event(
                    actor,
                    "config_" + action,
                    error.code if isinstance(error, ProtocolError) else "invalid_input",
                )
            raise

    def verify_user(self, request: Request, user: DeskIdentity) -> None:
        """Check for revocation after asynchronous waits.

        :param request: Original account proof.
        :param user: Grant at request start.
        :returns: None.
        :raises ProtocolError: The operator lost permission during the request.
        """
        if self.sessions.check_request(request) != user:
            raise ProtocolError("grants_changed", 403)

    async def dispatch_action(
        self, request: Request, user: DeskIdentity, action: str, item: ConfigRequest
    ) -> dict[str, Any]:
        """Keep evaluation outside SQLite transactions and recheck the exact source stamp.

        :param request: Authenticated HTTP request.
        :param user: Verified current identity.
        :param action: Registered route.
        :param item: Typed group selection.
        :returns: One authorized operation result.
        :raises ProtocolError: The selection is invalid or changed during evaluation.
        """
        owner = user.principal
        library = self.library
        if action == "status":
            return library.list_versions()
        if action == "receipt":
            receipt = library.read_receipt(owner, item.request_id or "")
            if not receipt:
                raise ProtocolError("unknown_config_request", 404)
            return receipt
        if action == "import":
            header = await asyncio.to_thread(
                run_preview,
                template=item.template,
                source=check_source(item.source or ""),
                header_only=True,
            )
            self.verify_user(request, user)
            item = ConfigRequest.model_validate(
                item.model_dump(exclude_unset=True) | {"template": check_name(header["template"])}
            )
        if action in EDIT_ACTIONS or action == "import":
            return library.apply_change(owner, action, item)
        row = library.read_version(item)
        source = check_source(row["source"])
        if action == "read":
            return dict(row)
        if action == "preview" and not item.day:
            raise ProtocolError("date_required", 422)
        result = await asyncio.to_thread(
            run_preview,
            template=item.template,
            source=source,
            day=str(item.day) if action == "preview" else "",
            parameters=item.parameters,
        )
        self.verify_user(request, user)
        library.read_version(item.model_copy(update={"stamp": row["stamp"]}))
        with library.db:
            library.store.write_event(
                owner,
                "config_" + action,
                "verified" if result["enabled"] else "disabled",
                context=f"{item.template}/{item.version}/{row['stamp']}",
            )
        return result
