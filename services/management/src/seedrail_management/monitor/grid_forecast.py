"""Combine private handoff facts with read-only previews of active main versions."""

import asyncio
import json
import sqlite3
from datetime import datetime
from functools import lru_cache
from typing import Any
from urllib.parse import urlencode

import httpx
from seedrail_contracts.grid_projections import GridProjection
from seedrail_contracts.rpc_transport import ProtocolError, send_message

from ..config.calendar_sources import read_calendars
from ..config.config_rules import check_source
from ..config.preview_runner import run_preview
from ..identity.folder_access import DeskIdentity, template_path
from ..seeding.seed_delivery import SeedDelivery
from ..seeding.seed_registry import read_publication
from .grid_registrations import attach_registrations, derive_reference


@lru_cache(maxsize=64)
def project_interval(
    template: str, source: str, inputs: str, day: str, stop: str, publications: str = "{}"
) -> dict[str, Any]:
    """Cache pure calendar evaluation across UI refreshes, never live status.

    :param template: Active template name.
    :param source: Exact published text, included in the cache key.
    :param inputs: Stable JSON encoding of the frozen effective bindings.
    :param publications: Active versions for cross-group calendars.
    :param day: First date selected by the predecessor.
    :param stop: Last possible business date before another registration.
    :returns: Ordered dates and task names without executable commands.
    :raises ProtocolError: The isolated Seeder could not validate or evaluate the template.
    """
    return run_preview(
        template=template,
        source=check_source(source),
        parameters=json.loads(inputs),
        day=day,
        forecast_end=stop,
        publications=json.loads(publications),
    )


def append_dates(
    output: list[dict[str, Any]],
    plan: dict[str, Any],
    days: list[dict[str, Any]],
    start: str | None,
) -> None:
    """Carry the first obstruction forward while preserving each immediate parent.

    :param output: Visible projected cells, separate from registered instances.
    :param plan: One authorized Scheduler handoff.
    :param days: Evaluated active template, in business-day order.
    :param start: Optional minimum displayed date. Earlier steps still advance the chain.
    :returns: None.
    """
    parent = plan["seeder"]
    expected = plan["expected_at"]
    blocked = plan["blocked"]
    cause = parent if blocked else None
    for index, batch in enumerate(days):
        day = batch["day"]
        if batch["group"] != plan["group"]:
            break
        if not start or day >= start:
            registered = set(plan["registered"].get(day, []))
            for name in batch["names"]:
                if name in registered:
                    continue
                output.append(
                    dict(
                        key=dict(task_instance_id=name, as_of_date=day),
                        group=plan["group"],
                        seeder=parent,
                        official=plan.get("official"),
                        **batch.get("timing", {}).get(name, {}),
                        parents=batch.get("parents", {}).get(name, []),
                        expected_at=expected,
                        projected=index > 0,
                        blocked=blocked,
                        blocked_by=cause,
                    )
                )
        parent = dict(task_instance_id=batch["seeder"], as_of_date=day)
        if not blocked and (batch["skipped"] or batch["paused"]):
            blocked, cause = ("Skipped" if batch["skipped"] else "Paused"), parent
        # A projected child cannot start earlier than its own registration.
        if not expected or datetime.fromisoformat(batch["not_before"]) > datetime.fromisoformat(
            expected
        ):
            expected = batch["not_before"]


def match_origins(db: sqlite3.Connection, result: dict[str, Any]) -> None:
    """Join only verified automatic submissions to their visible originating attempts.

    :param db: Private Management journal.
    :param result: Single authorized Scheduler view, including private receipt identities.
    :returns: None. No private request identities or credentials reach the browser.
    :raises sqlite3.Error: The journal could not be read.
    """
    origins = result.pop("_origins")
    if not origins:
        return
    attempts = origins["attempts"]
    links = {cell["submission"] for cell in origins["children"]}
    parents = {
        row[0]: (row[1], row[2])
        for row in db.execute(
            """SELECT id,parent,json_extract(info,'$.parent_execution') FROM seed_runs
            WHERE id IN (SELECT value FROM json_each(?)) AND parent<>''
            AND json_extract(info,'$.runtime_source')=?""",
            (json.dumps(sorted(links)), result["source"]),
        )
    }
    cells = {(c["key"]["task_instance_id"], c["key"]["as_of_date"]): c for c in result["items"]}
    for child in origins["children"]:
        record = parents.get(child["submission"])
        if record:
            parent, eid = record
            attempt = attempts.get(str(eid))
            if attempt and attempt["parent"] == parent:
                edge = dict(key=attempt["key"], version=attempt["version"])
                if attempt["detail"]:
                    edge.update(execution_id=eid, execution_number=attempt["number"])
                key = child["key"]
                cells[key["task_instance_id"], key["as_of_date"]]["created_by"] = edge


async def enrich_grid(
    db: sqlite3.Connection,
    user: DeskIdentity,
    result: dict[str, Any],
    params: dict[str, str],
    delivery: SeedDelivery,
) -> None:
    """Strip private bindings even if an isolated prediction is unavailable.

    :param db: Management template library.
    :param user: Current folder grants, checked independently of historical grants.
    :param result: Internal Scheduler snapshot to sanitize before the Web response.
    :param params: Original grid selection including verified read grants.
    :param delivery: Internal read-only connection to the Scheduler.
    :returns: None. Failures leave registered facts intact and signal incomplete projections.
    :raises sqlite3.Error: The current template publication could not be checked.
    """
    # A directory grant can change between two successful requests without
    # advancing the Scheduler journal. Never join those views in the browser.
    result["access_stamp"] = derive_reference(user.principal, params["access"])
    plans = result.pop("handoffs")
    output: list[dict[str, Any]] = []
    incomplete = False
    versions: dict[str, sqlite3.Row] = {}
    publications = json.dumps(read_calendars(db)) if plans else ""
    for plan in plans:
        template = plan["template"]
        version = read_publication(db, template)
        if not version or not user.allows_access("task_view", template_path(db, template)):
            continue
        try:
            report = await asyncio.to_thread(
                project_interval,
                template,
                version["source"],
                json.dumps(plan["parameters"], sort_keys=True),
                plan["target"],
                plan["stop"],
                publications,
            )
        except ProtocolError:
            incomplete = True
            continue
        if version != read_publication(db, template) or report.get("error"):
            incomplete = True
            continue
        incomplete |= report.get("truncated", False)
        versions[template] = version
        plan["official"] = version["official"]
        append_dates(
            output,
            plan,
            report.get("days", []),
            None if params.get("anchor") else result["range_start"],
        )
        if len(output) > 4000:
            incomplete = True
            break
    forecasts: list[dict[str, Any]] = []
    if output:
        # Suppress ambiguous future keys instead of drawing a guessed dependency.
        selected = {(i["key"]["task_instance_id"], i["key"]["as_of_date"]): i for i in output}
        if len(selected) != len(output):
            incomplete = True
            seen: set[tuple[str, str]] = set()
            for item in output:
                key = (item["key"]["task_instance_id"], item["key"]["as_of_date"])
                if key in seen:
                    selected.pop(key, None)
                seen.add(key)
        payload = GridProjection.model_validate(
            dict(
                source=result["source"],
                revision=result["revision"],
                candidates=[dict(key=o["key"], parents=o["parents"]) for o in selected.values()],
            )
        )
        try:
            response = await send_message(
                delivery.client,
                delivery.peer,
                "management/grid/resolve?" + urlencode(params),
                payload,
            )
        except httpx.HTTPError:
            incomplete = True
        else:
            if publications != json.dumps(read_calendars(db)) or any(
                row != read_publication(db, t) for t, row in versions.items()
            ):
                incomplete = True
            else:
                result.update(response.json())
                result.pop("handoffs")
                incomplete |= result["truncated"]
                for row in result["_predictions"]:
                    key = row["key"]
                    forecasts.append(selected[key["task_instance_id"], key["as_of_date"]] | row)
    result.pop("_predictions")
    match_origins(db, result)
    attach_registrations(db, user, result, params.get("group", ""))
    result.update(forecasts=forecasts, forecasts_truncated=incomplete)
