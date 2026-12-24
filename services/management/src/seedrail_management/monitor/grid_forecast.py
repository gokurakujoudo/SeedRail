"""Combine private handoff facts with read-only previews of active main versions."""

import asyncio
import json
import sqlite3
from datetime import datetime
from functools import lru_cache
from typing import Any

from seedrail_contracts.rpc_transport import ProtocolError

from ..config.config_rules import check_source
from ..config.preview_runner import run_preview
from ..identity.folder_access import DeskIdentity, template_path
from ..seeding.seed_registry import read_publication


@lru_cache(maxsize=64)
def project_interval(
    template: str, source: str, inputs: str, day: str, stop: str
) -> dict[str, Any]:
    """Cache pure calendar evaluation across UI refreshes, never live status.

    :param template: Active template name.
    :param source: Exact published text, included in the cache key.
    :param inputs: Stable JSON encoding of the frozen effective bindings.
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
                if name in registered or (plan["rows"] and name not in plan["rows"]):
                    continue
                output.append(
                    dict(
                        key=dict(task_instance_id=name, as_of_date=day),
                        group=plan["group"],
                        seeder=parent,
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


async def enrich_grid(
    db: sqlite3.Connection, user: DeskIdentity, result: dict[str, Any], limit: int
) -> None:
    """Strip private bindings even if an isolated prediction is unavailable.

    :param db: Management template library.
    :param user: Current folder grants, checked independently of historical grants.
    :param result: Internal Scheduler snapshot to sanitize before the Web response.
    :param limit: Combined maximum of registered and projected cells.
    :returns: None. Failures leave registered facts intact and signal incomplete projections.
    :raises sqlite3.Error: The current template publication could not be checked.
    """
    plans = result.pop("handoffs")
    output: list[dict[str, Any]] = []
    incomplete = False
    remaining = limit - result["total"]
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
            )
        except ProtocolError:
            incomplete = True
            continue
        if version != read_publication(db, template) or report.get("error"):
            incomplete = True
            continue
        incomplete |= report.get("truncated", False)
        append_dates(output, plan, report.get("days", []), result["range_start"])
        if len(output) > remaining:
            incomplete = True
            break
    result.update(forecasts=output[:remaining], forecasts_truncated=incomplete)
