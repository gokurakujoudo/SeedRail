"""Inspect an editor, review or activation candidate against the active publication."""

import asyncio
import json
import sqlite3
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlencode

from seedrail_contracts.rpc_transport import ProtocolError

from ..identity.folder_access import VIEW, DeskIdentity, template_path
from .calendar_sources import read_calendars
from .config_models import ConfigRequest
from .config_rules import check_name, check_source
from .continuation_impact import trace_successors
from .impact_cache import ImpactCache
from .preview_runner import run_preview
from .reference_scan import list_references

type ImpactReader = Callable[[str], Awaitable[dict[str, object]]]


async def describe_structure(template: str, source: str, cache: ImpactCache) -> dict[str, Any]:
    """Ask the isolated interpreter for declarations only, never launch tasks.

    :param template: Permanent identifier, even for a file with an implicit ID.
    :param source: Original or proposed single-file configuration.
    :param cache: Previous successful declarations for this Management service.
    :returns: Checked metadata or a non-blocking reason for unavailable validation.
    """
    key, result = cache.structures.read_source(template, source)
    if result is not None:
        return result
    try:
        result = await asyncio.to_thread(run_preview, template=template, source=source)
    except ProtocolError as error:
        return dict(error=error.code)
    cache.structures.store_result(key, result)
    return result


async def inspect_impact(
    db: sqlite3.Connection,
    user: DeskIdentity,
    item: ConfigRequest,
    reader: ImpactReader | None,
    cache: ImpactCache | None = None,
) -> dict[str, Any]:
    """Check both sides before exposing code positions or execution evidence.

    :param db: Local template and Seed journal.
    :param user: Authenticated reviewer or author.
    :param item: Target template and proposed file, never an instruction to publish.
    :param reader: Optional service bridge for operational data.
    :param cache: Static file analyses shared across requests to the same library.
    :returns: Structural comparison and separately authorized operational impact.
    :raises ProtocolError: Access denied, invalid source, or an active version changed.
    :raises sqlite3.Error: Metadata could not be read.
    """
    template = check_name(item.template)
    scope = template_path(db, template)
    user.require_access(VIEW, scope)
    if not db.execute("SELECT 1 FROM template_groups WHERE template=?", (template,)).fetchone():
        raise ProtocolError("unknown_template", 404)
    source = check_source(item.source or "")
    publications = read_calendars(db)
    active = publications.get(template)
    cache = cache or ImpactCache()
    before = await describe_structure(template, active["source"], cache) if active else {}
    proposal = await describe_structure(template, source, cache) if source else {"enabled": False}
    refs, limited = list_references(db, user, template, cache)
    result: dict[str, Any] = dict(
        before=before,
        after=proposal,
        official=active["official"] if active else None,
        references=refs,
        restricted="" not in user.allowed_folders(VIEW),
        truncated=limited,
        observation="restricted",
    )
    if user.allows_access("read_formal", scope):
        result["observation"] = "offline"
        if reader:
            grants = {r: sorted(user.allowed_folders(r)) for r in ("task_view", "read_formal")}
            access = json.dumps(dict(grants, read_temporary=[]))
            try:
                runtime: dict[str, Any] = await reader(
                    "template-impact?" + urlencode(dict(template=template, access=access))
                )
            except ProtocolError:
                # Keep the offline report subject to the same publication check.
                pass
            else:
                projected = dict(publications)
                projected[template] = dict(
                    template=template, source=source, official=0, version="proposal", sequence=0
                )
                await trace_successors(
                    db,
                    user,
                    template,
                    proposal,
                    runtime,
                    projected,
                    {r["template"] for r in refs if r["active"]},
                )
                result.update(observation="current", runtime=runtime)
    if publications != read_calendars(db):
        raise ProtocolError("main_changed")
    return result
