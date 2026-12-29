"""Expose manual and Worker-initiated seeding through one protected submission path."""

import asyncio
import json
import secrets
from datetime import UTC, date, datetime
from hashlib import sha256
from typing import Any

import httpx
from fastapi import FastAPI, Request
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.seed_batches import collect_fields

from ..config.calendar_sources import read_calendars, verify_calendars
from ..config.config_models import ManagementSettings
from ..config.config_rules import check_content, check_source
from ..config.config_service import ConfigService
from ..config.preview_runner import run_preview
from ..identity.access_store import DeskIdentity
from ..identity.folder_access import EXECUTE, template_path
from .historical_seeds import HistoricalSeeds
from .history_changes import HistoryComparisons
from .registration_scope import (
    bind_origin,
    check_series,
    describe_scope,
    select_names,
    verify_origin,
)
from .seed_delivery import build_document
from .seed_inputs import ContinuationRequest, SeedSelection
from .seed_registry import read_publication, verify_parent


class SeedService(HistoricalSeeds):
    """Serialize confirmation and submission without holding SQLite across network calls."""

    def __init__(
        self,
        app: FastAPI,
        config: ConfigService,
        settings: ManagementSettings,
        client: httpx.AsyncClient,
    ) -> None:
        """Register authenticated local routes.

        :param app: Management server.
        :param config: Template library and live session checks.
        :param settings: Local service ports.
        :param client: Authenticated Scheduler transport.
        :returns: None.
        :raises sqlite3.Error: The request journal could not be installed.
        """
        super().__init__(app, config, settings, client)
        self.port = settings.port
        self.comparisons = HistoryComparisons()
        app.post("/v1/seeders/history")(self.run_history)
        app.post("/v1/seeders/run")(self.run_manual)
        app.post("/v1/seeders/advance")(self.advance_series)

    async def run_manual(self, request: Request) -> dict[str, Any]:
        """Resolve a manual date against exactly the selected production snapshot.

        :param request: Template, date, parameters and optional overwrite confirmation.
        :returns: Receipt or the exact existing version requiring confirmation.
        :raises ProtocolError: Access, template activation or runtime check failed.
        :raises ValueError: Invalid date, parameters or ambiguous fields.
        """
        user = self.config.sessions.check_request(request)
        user.require_access(EXECUTE)
        body = check_source((await request.body()).decode())
        item = SeedSelection.model_validate(json.loads(body, object_pairs_hook=collect_fields))
        async with self.lock:
            self.config.verify_user(request, user)
            return await self.submit_date(item, request, user)

    async def advance_series(self, request: Request) -> dict[str, Any]:
        """Accept only the fixed successor of a currently dispatched Seeder.

        :param request: Worker capability and frozen successor date.
        :returns: Registration or explicit inactive-group skip.
        :raises ProtocolError: Invalid capability, changed parent or unexpected date.
        :raises ValueError: Invalid request encoding.
        """
        body = ContinuationRequest.model_validate(
            json.loads(await request.body(), object_pairs_hook=collect_fields)
        )
        grant = request.headers.get("authorization", "").removeprefix("Bearer ")
        async with self.lock:
            row = self.db.execute("SELECT * FROM seed_runs WHERE grant=?", (grant,)).fetchone()
            if not row:
                raise ProtocolError("unknown_continuation", 403)
            info = json.loads(row["info"])
            if body.day != info["target"]:
                raise ProtocolError("unexpected_seed_date", 403)
            runtime = await self.delivery.read_runtime()
            verify_parent(runtime, info.get("runtime_source"), row["id"], body.execution)
            active = read_publication(self.db, info["template"])
            item = SeedSelection(
                template=info["template"],
                version=active["version"] if active else "",
                day=date.fromisoformat(info["target"]),
                request_id=str(body.execution),
                parameters=info["parameters"],
            )
            return await self.submit_date(item, request, None, row["id"], runtime["source"])

    async def submit_date(
        self,
        item: SeedSelection,
        request: Request,
        user: DeskIdentity | None,
        parent: str = "",
        source: str = "",
    ) -> dict[str, Any]:
        """Freeze effective inputs, protect same-day links and journal before delivery.

        :param item: Validated manual selection or derived Worker request.
        :param request: Original session for final revocation checks.
        :param user: Operator, absent for an authenticated Worker.
        :param parent: Originating submission for an automatic continuation.
        :param source: Runtime that dispatched the automatic continuation.
        :returns: Confirmation, skip or delivery receipt.
        :raises ProtocolError: Policy or version changed, or invalid preview.
        :raises sqlite3.Error: Cannot persist the submission intent.
        :raises ValueError: Invalid evaluated task definitions.
        """
        path = template_path(self.db, item.template)
        if user:
            user.require_access(EXECUTE, path)
        actor = user.principal if user else None
        key = sha256(json.dumps([actor, parent, item.request_id]).encode()).hexdigest()
        fingerprint = sha256(item.model_dump_json().encode()).hexdigest()
        if (
            not user
            and self.db.execute("SELECT 1 FROM continuation_skips WHERE id=?", (key,)).fetchone()
        ):
            return dict(status="disabled")
        previous = self.db.execute("SELECT * FROM seed_runs WHERE id=?", (key,)).fetchone()
        if previous:
            if user:
                user.require_access(EXECUTE, tuple(json.loads(previous["info"])["scope"]))
            if user and previous["fingerprint"] != fingerprint:
                raise ProtocolError("request_changed")
            return dict(status=previous["status"], series=previous["series"])
        item = bind_origin(self.db, item, path)
        version = read_publication(self.db, item.template)
        if version and version["version"] != item.version:
            raise ProtocolError("main_changed")
        result = (
            await asyncio.to_thread(
                run_preview,
                template=item.template,
                source=check_source(version["source"]),
                day=str(item.day),
                parameters=item.parameters,
                expressions=item.expressions,
                publications=read_calendars(self.db),
                task_names=select_names(item),
                include_seeder=item.include,
            )
            if version
            else None
        )
        if user and (not version or not result or not result.get("enabled", True)):
            raise ProtocolError("inactive_group")
        if result and "error" in result:
            raise ProtocolError(result["error"], 422)
        # An automatic skip is durable too. Recheck its parent and publication before recording it.
        runtime = await self.delivery.read_runtime()
        if user:
            self.config.verify_user(request, user)
            verify_origin(self.db, item, path, runtime["source"])
        else:
            verify_parent(runtime, source, parent, int(item.request_id))
        if version != read_publication(self.db, item.template) or path != template_path(
            self.db, item.template
        ):
            raise ProtocolError("main_changed")
        if not version or not result or not result.get("enabled", True):
            self.record_skip(item, parent, key, path, version["official"] if version else None)
            return dict(status="disabled")
        verify_calendars(self.db, [result])
        preview = result["preview"]
        params = preview["parameters"]
        series = check_series(item, preview)
        group = preview["group"]
        day = str(item.day)
        same = next(
            (
                i
                for i in runtime["items"]
                if i["current"] and i["group"] == group and i["day"] == day
            ),
            None,
        )
        include = item.include
        expected = -1
        observation = ""
        reason = ""
        reserved = [group + ".seeder", day] in runtime["reserved"]
        if include and not user and (same or reserved):
            include = False
            reason = "existing_seeder"
        elif same and include:
            assert user
            user.require_access(EXECUTE, tuple(same["scope"]))
            expected = same["version"]
            observation = same["observation"]
            facts = [
                runtime["source"],
                group,
                day,
                expected,
                series,
                item.version,
                version["sequence"],
                observation,
                params,
                result["calendar_sources"],
                item.task_names,
                key,
            ]
            confirmation = sha256(json.dumps(facts).encode()).hexdigest()
            if item.confirmation != confirmation:
                return dict(
                    status="confirm",
                    confirmation=confirmation,
                    group=group,
                    day=day,
                    existing=same,
                )
        elif item.confirmation:
            raise ProtocolError("seeder_changed")
        tasks = preview["tasks"]
        spec = next((t for t in tasks if t["task_id"] == "seeder"), dict[str, Any]())
        info = dict(
            template=item.template,
            version=item.version,
            official=version["official"],
            parameters=params,
            group=group,
            day=day,
            actor=actor,
            request_id=item.request_id,
            scope=path,
            business_offsets=result["business_offsets"],
            parent_execution=None if user else int(item.request_id),
            runtime_source=runtime["source"],
            created=datetime.now(UTC).isoformat(),
            include=include,
            target=date.fromisoformat(spec["argv"][-1]).isoformat() if spec else "",
            **describe_scope(result, item.include),
            seeder=dict(spec, business_calendar=result["seeder_calendar"]),
            reason=reason,
            count=len(tasks) - bool(spec),
        )
        check_content(json.dumps(info))
        grant = secrets.token_urlsafe(32)
        document = build_document(info, tasks, key, self.port, grant)
        with self.db:
            self.db.execute(
                "INSERT INTO seed_runs VALUES(?,?,?,?,?,?,?)",
                (
                    key,
                    series,
                    grant if include else None,
                    json.dumps(info),
                    "pending",
                    fingerprint,
                    parent,
                ),
            )
            self.store.write_event(
                actor,
                "seed_run",
                "pending",
                key,
                as_of_date=day,
                context=json.dumps([group, include, reason]),
            )
        status = await self.delivery.send_batch(
            key,
            document,
            expected=expected,
            observation=observation,
            parent=parent,
            parent_execution=info["parent_execution"] or 0,
            source=runtime["source"],
            grants=json.dumps(sorted(user.allowed_folders(EXECUTE)) if user else []),
        )
        return dict(status=status, series=series, reason=reason)
