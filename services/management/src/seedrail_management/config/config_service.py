"""Serve single-template version operations without contacting production services."""

import asyncio
import json
from typing import Any

from fastapi import FastAPI, Request
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.seed_batches import collect_fields

from ..identity.access_store import AccessStore, DeskIdentity
from ..identity.folder_access import EDIT, VIEW, folder_path, template_path
from ..identity.web_sessions import WebSessions
from ..reviews.folder_policy import list_impact, resolve_policy
from ..reviews.release_effects import ReleaseQuery, describe_report, explain_pair
from ..reviews.release_lookup import check_release_access, read_scenario
from ..reviews.review_actions import apply_review
from ..reviews.review_checks import ReviewChecks
from ..reviews.review_details import check_round, describe_review
from ..reviews.review_inputs import REVIEW_ACTIONS, ReviewInput
from .access_notes import read_access_notes
from .calendar_sources import read_calendars
from .calendar_visibility import restrict_calendars
from .config_models import ConfigRequest, PreviewRequest
from .config_rules import check_content, check_name, check_source
from .folder_store import FOLDER_ACTIONS
from .impact_cache import ImpactCache
from .library_access import check_target, filter_catalog
from .preview_runner import preserve_defaults, run_preview
from .template_impact import ImpactReader, inspect_impact
from .template_store import TemplateStore

EDIT_ACTIONS = ("import", "create_template", "save", "save_as", "delete", *FOLDER_ACTIONS)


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
        self.checks = ReviewChecks(store.db)
        self.impact_reader: ImpactReader | None = None
        self.impact_cache = ImpactCache()
        for action in (
            *REVIEW_ACTIONS,
            "explain_release",
            "status",
            "impact",
            "read",
            "check",
            "preview",
            "format",
            *EDIT_ACTIONS,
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
            user.require_access(VIEW)
            if action in EDIT_ACTIONS:
                user.require_access(EDIT)
            body = await request.body()
            if len(body) > 2 * 1024 * 1024:
                raise ProtocolError("configuration_too_large", 413)
            fields = json.loads(body, object_pairs_hook=collect_fields)
            if action == "explain_release":
                query = ReleaseQuery.model_validate(fields)
                check_content(query.model_dump_json())
                self.verify_user(request, user)
                pair = read_scenario(self.library.db, user, query)
                result = await asyncio.to_thread(explain_pair, query, pair)
                self.verify_user(request, user)
                check_release_access(self.library.db, user, query.pr)
                return result
            if action in REVIEW_ACTIONS:
                change = ReviewInput.model_validate(fields)
                check_content(change.model_dump_json())
                self.verify_user(request, user)
                response = await self.handle_review(user, action, change)
                self.verify_user(request, user)
                restrict_calendars(self.library.db, user, response)
                return response
            schema = PreviewRequest if action == "preview" else ConfigRequest
            item = schema.model_validate(fields)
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

    async def handle_review(
        self, user: DeskIdentity, action: str, item: ReviewInput
    ) -> dict[str, Any]:
        """Route paired simulations and keep subprocesses outside write transactions.

        :param user: Authenticated configuration reader.
        :param action: Registered review operation.
        :param item: Parsed review request.
        :returns: Review detail, private simulations, policy or receipt.
        :raises ProtocolError: Access denied, stale comparison or invalid operation.
        """
        db = self.library.db
        if action in ("review", "folder_policy"):
            with db:
                db.execute("BEGIN")
                if action == "review":
                    data = describe_review(db, item.pr)
                    user.require_access(VIEW, folder_path(db, data["folder_id"]))
                    return data
                user.require_access(VIEW, folder_path(db, item.folder_id))
                return dict(
                    resolve_policy(db, item.folder_id), impact=list_impact(db, item.folder_id)
                )
        if action == "simulate_review":
            check_round(db, item)
            user.require_access(VIEW, template_path(db, item.template))
            return await self.checks.run_trial(
                user.principal, item.pr, item.revision, item.model_dump(mode="json")["samples"]
            )
        result = apply_review(self.library, user, action, item)
        if action in ("submit_review", "merge_review", "retry_checks"):
            await self.checks.finish_checks()
        return result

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
            return filter_catalog(library.db, user, library.list_versions())
        if action == "impact":
            report = await inspect_impact(
                library.db, user, item, self.impact_reader, self.impact_cache
            )
            self.verify_user(request, user)
            return report
        if action == "receipt":
            receipt = library.read_receipt(owner, item.request_id or "", user=user)
            if not receipt:
                raise ProtocolError("unknown_config_request", 404)
            return receipt
        if action == "import":
            header = await asyncio.to_thread(
                run_preview,
                template=item.template,
                source=check_source(item.source or ""),
                header_only=True,
                filename=item.filename,
            )
            self.verify_user(request, user)
            item = ConfigRequest.model_validate(
                item.model_dump(exclude_unset=True) | {"template": check_name(header["template"])}
            )
        if action in EDIT_ACTIONS:
            return library.apply_change(owner, action, item, user)
        check_target(library.db, user, action, item)
        row = library.read_version(item)
        if action == "format":
            if row["official"] is not None or row["owner"] != owner:
                raise ProtocolError("branch_owner_required", 403)
            result = await asyncio.to_thread(
                run_preview, format_only=True, source=check_source(item.source or "")
            )
            self.verify_user(request, user)
            check_target(library.db, user, action, item)
            library.read_version(item.model_copy(update={"stamp": row["stamp"]}))
            check_source(result.get("source", ""))
            return result
        source = check_source(row["source"])
        if action == "read":
            return dict(row)
        if action == "preview" and not item.day:
            raise ProtocolError("date_required", 422)
        result = await asyncio.to_thread(
            run_preview,
            template=item.template,
            source=source,
            publications=read_calendars(library.db),
            day=str(item.day) if action == "preview" else "",
            parameters=item.parameters,
            expressions=item.expressions if isinstance(item, PreviewRequest) else {},
        )
        self.verify_user(request, user)
        check_target(library.db, user, action, item)
        library.read_version(item.model_copy(update={"stamp": row["stamp"]}))
        restrict_calendars(library.db, user, result)
        preserve_defaults(result)
        if "preview" in result:
            result["rule_effects"] = describe_report(result)
            result["access_notes"] = read_access_notes(
                library.db, user, self.sessions.config.access_notes, row, result["preview"]["tasks"]
            )
            result["parameter_json"] = json.dumps(
                result["preview"]["parameters"], ensure_ascii=False
            )
        with library.db:
            library.store.write_event(
                owner,
                "config_" + action,
                "unverified"
                if "error" in result
                else "verified"
                if result["enabled"]
                else "disabled",
                context=f"{item.template}/{item.version}/{row['stamp']}",
            )
        return result
