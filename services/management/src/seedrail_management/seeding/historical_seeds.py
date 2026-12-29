"""Freeze a multi-date preview and send the chosen replacements in one operation."""

import asyncio
import json
import secrets
import sqlite3
from dataclasses import replace
from datetime import UTC, date, datetime
from hashlib import sha256
from typing import Any

import httpx
from fastapi import Request
from seedrail_contracts.historical_seeds import HistoricalRequest
from seedrail_contracts.rpc_transport import ProtocolError, send_message
from seedrail_contracts.seed_batches import SeedBatch, collect_fields

from ..config.calendar_sources import read_calendars, verify_calendars
from ..config.config_rules import check_source
from ..config.preview_runner import run_preview
from ..identity.folder_access import EXECUTE, template_path
from .history_changes import REFERENCE_HEADER, HistoryComparisons, comparison_owner
from .history_report import check_stop_support, describe_review
from .history_selection import prepare_selection
from .registration_scope import (
    bind_origin,
    check_series,
    describe_scope,
    select_names,
    verify_origin,
)
from .seed_delivery import build_document, status_rank
from .seed_inputs import HistorySelection
from .seed_registry import read_publication
from .seed_views import SeedViews


class HistoricalSeeds(SeedViews):
    """Keep a frozen submission per date and one auditable decision per window."""

    port: int
    comparisons: HistoryComparisons

    async def run_history(self, request: Request) -> dict[str, Any]:
        """Check all dates and take an explicit selection under the same publication gate.

        :param request: Authenticated input and optional confirmation.
        :returns: Read-only comparisons or the original registration receipt.
        :raises ProtocolError: The date range, authorization or observed template changed.
        :raises ValueError: Invalid options or ambiguous fields.
        :raises sqlite3.Error: The business journal could not record an intent.
        """
        user = self.config.sessions.check_request(request)
        previous = self.comparisons.consume_reference(request)
        body = check_source((await request.body()).decode())
        item = HistorySelection.model_validate(json.loads(body, object_pairs_hook=collect_fields))
        if item.confirmation and REFERENCE_HEADER in request.headers:
            raise ProtocolError("invalid_selection", 422)
        if item.end and (item.end < item.day or item.include):
            raise ProtocolError("invalid_range", 422)
        if item.deadline and item.deadline.tzinfo is None:
            raise ProtocolError("invalid_deadline", 422)
        batch = sha256(json.dumps([user.principal, item.request_id]).encode()).hexdigest()
        fingerprint = sha256(item.model_dump_json().encode()).hexdigest()
        scope = template_path(self.db, item.template)
        user.require_access(EXECUTE, scope)
        async with self.lock:
            self.config.verify_user(request, user)
            prior = self.db.execute(
                "SELECT * FROM seed_runs WHERE json_extract(info,'$.batch')=?", (batch,)
            ).fetchall()
            if prior:
                if prior[0]["fingerprint"] != fingerprint:
                    raise ProtocolError("request_changed")
                for row in prior:
                    user.require_access(EXECUTE, tuple(json.loads(row["info"])["scope"]))
                saved = max(prior, key=lambda r: status_rank(r["status"]))
                return dict(status=saved["status"], series=saved["series"], batch=batch)
            item = bind_origin(self.db, item, scope)
            version = read_publication(self.db, item.template)
            if not version or version["version"] != item.version:
                raise ProtocolError("main_changed")
            result = await asyncio.to_thread(
                run_preview,
                template=item.template,
                source=check_source(version["source"]),
                parameters=item.parameters,
                expressions=item.expressions,
                publications=read_calendars(self.db),
                task_names=select_names(item),
                include_seeder=item.include,
                day=str(item.day),
                history_end=str(item.end or ""),
            )
            if "error" in result or not result.get("enabled", True):
                raise ProtocolError(
                    result["error"]
                    if result.get("error") in ("upstream_unavailable", "identity_changed")
                    else "invalid_group_preview",
                    422,
                )
            reports = result.get("days", [result])
            if not reports:
                raise ProtocolError("empty_window", 422)
            self.config.verify_user(request, user)
            if version != read_publication(self.db, item.template) or scope != template_path(
                self.db, item.template
            ):
                raise ProtocolError("main_changed")
            records: dict[str, dict[str, Any]] = {}
            days: list[SeedBatch] = []
            for report in reports:
                origin, record = self.build_day(item, report, batch, scope, user.principal, version)
                records[origin.seed_id] = record
                days.append(origin)
            envelope = HistoricalRequest(
                days=tuple(days),
                grants=tuple(sorted(user.allowed_folders(EXECUTE))),
                downstream_grants=tuple(sorted(user.allowed_folders("task_view"))),
                omitted_names=tuple(records[days[0].seed_id]["info"]["omitted"]),
                deadline=item.deadline.astimezone(UTC) if item.deadline else None,
                confirmation=item.confirmation,
                selected=item.selected,
            )
            review = await self.send_history(envelope.model_copy(update={"confirmation": ""}))
            self.config.verify_user(request, user)
            if version != read_publication(self.db, item.template) or scope != template_path(
                self.db, item.template
            ):
                raise ProtocolError("main_changed")
            verify_calendars(self.db, reports)
            history = verify_origin(self.db, item, scope, review["source"])
            check_stop_support(review)
            if not item.confirmation:
                describe_review(self.db, user, review, records, version, history)
                owner = comparison_owner(request, user, item, review["source"], scope)
                self.comparisons.add_reference(review, owner, previous)
                return review
            if review["confirmation"] != item.confirmation:
                raise ProtocolError("history_changed")
            for record in records.values():
                record["info"]["runtime_source"] = review["source"]
            prepare_selection(records, review["items"], item.selected)
            receipt = await self.commit_history(
                envelope, records, batch, fingerprint, user.principal
            )
            self.config.verify_user(request, user)
            return receipt

    def build_day(
        self,
        item: HistorySelection,
        report: dict[str, Any],
        batch: str,
        scope: tuple[str, ...],
        principal: str,
        publication: sqlite3.Row,
    ) -> tuple[SeedBatch, dict[str, Any]]:
        """Apply a common inclusive start deadline without modifying durations.

        :param item: Requested template and explicit replacements.
        :param report: Fully evaluated daily simulation.
        :param batch: Stable desk request identity.
        :param scope: Registered template ancestry.
        :param principal: Responsible operator.
        :param publication: Main version and revision of the activation decision.
        :returns: Per-day Scheduler source and a private desk record.
        :raises ProtocolError: The parameter set would change a locked series.
        :raises ValueError: Invalid time window or command.
        """
        preview = report["preview"]
        day = preview["date"]
        inputs = item.model_dump_json(exclude={"selected", "confirmation"})
        identity = [batch, inputs, scope, day, publication["sequence"], report["calendar_sources"]]
        key = sha256(json.dumps(identity).encode()).hexdigest()
        series = check_series(item, preview)
        link = next((t for t in preview["tasks"] if t["task_id"] == "seeder"), dict[str, Any]())
        if item.include and item.deadline:
            link = dict(link, deadline=item.deadline.astimezone(UTC).isoformat())
        grant = secrets.token_urlsafe(32)
        info = dict(
            template=item.template,
            version=item.version,
            official=publication["official"],
            parameters=preview["parameters"],
            group=preview["group"],
            day=day,
            actor=principal,
            request_id=item.request_id,
            scope=scope,
            business_offsets=report["business_offsets"],
            parent_execution=None,
            created=datetime.now(UTC).isoformat(),
            include=item.include,
            target=date.fromisoformat(link["argv"][-1]).isoformat() if link else "",
            **describe_scope(report, item.include),
            seeder=dict(link, business_calendar=report["seeder_calendar"]),
            reason="historical",
            batch=batch,
            deadline=item.deadline.astimezone(UTC).isoformat() if item.deadline else None,
        )
        origin = build_document(info, preview["tasks"], key, self.port, grant).root
        return replace(origin, submission_id="desk." + key), dict(
            info=info, grant=grant, series=series
        )

    async def send_history(self, envelope: HistoricalRequest) -> dict[str, Any]:
        """Forward an authenticated plan without automatic retries.

        :param envelope: Trusted daily definitions and execution grants.
        :returns: Scheduler comparisons or delivery confirmation.
        :raises ProtocolError: A rejected selection or uncertain response.
        """
        try:
            reply = await send_message(
                self.delivery.client, self.delivery.peer, "management/history", envelope
            )
            return dict(reply.json())
        except httpx.HTTPStatusError as exc:
            raise ProtocolError(exc.response.json()["code"], exc.response.status_code) from exc
        except httpx.HTTPError as exc:
            raise ProtocolError("scheduler_unavailable", 503) from exc

    async def commit_history(
        self,
        envelope: HistoricalRequest,
        records: dict[str, dict[str, Any]],
        batch: str,
        fingerprint: str,
        principal: str,
    ) -> dict[str, Any]:
        """Record the exact selected keys before crossing the network boundary.

        :param envelope: Attested comparison with selected existing task keys.
        :param records: Day metadata for display and optional single-day continuation.
        :param batch: Shared identity for the complete request.
        :param fingerprint: Guard against request key reuse.
        :param principal: Audit identity.
        :returns: Submission status or a pending record after transport loss.
        :raises ProtocolError: The confirmed observation has changed.
        :raises sqlite3.Error: Local registration failed.
        """
        with self.db:
            for day in envelope.days:
                record = records[day.seed_id]
                info = record["info"]
                status = "pending" if info["count"] or info["include"] else "unchanged"
                self.db.execute(
                    "INSERT INTO seed_runs VALUES(?,?,?,?,?,?,?)",
                    (
                        day.seed_id,
                        record["series"],
                        record["grant"] if info["include"] else None,
                        json.dumps(info),
                        status,
                        fingerprint,
                        "",
                    ),
                )
            if not any(r["info"]["count"] or r["info"]["include"] for r in records.values()):
                self.store.write_event(principal, "history", "unchanged", batch)
                return dict(
                    status="unchanged", batch=batch, series=next(iter(records.values()))["series"]
                )
            self.store.write_event(principal, "history", "pending", batch)
        try:
            reply = await self.send_history(envelope)
        except ProtocolError as exc:
            if exc.status >= 500:
                return dict(
                    status="pending", batch=batch, series=next(iter(records.values()))["series"]
                )
            with self.db:
                self.db.execute(
                    "UPDATE seed_runs SET status='rejected',info=json_set(info,'$.rejection',?) "
                    "WHERE json_extract(info,'$.batch')=?",
                    (exc.code, batch),
                )
                self.store.write_event(principal, "history", "rejected", batch, context=exc.code)
            raise
        with self.db:
            self.store.write_event(principal, "history", "accepted", batch)
        # All included dates share the same activation and stop barrier.
        status = await self.delivery.send_batch(reply["submitted"][0])
        with self.db:
            self.db.execute(
                "UPDATE seed_runs SET status=? WHERE json_extract(info,'$.batch')=? AND status='pending'",
                (status, batch),
            )
        return dict(status=status, series=records[reply["submitted"][0]]["series"], batch=batch)
