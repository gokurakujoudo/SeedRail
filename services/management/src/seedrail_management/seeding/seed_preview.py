"""Distinguish a read-only forecast from a registered successor."""

import asyncio
import json
from hashlib import sha256
from typing import Any
from urllib.parse import urlencode

import httpx
from seedrail_contracts.rpc_messages import SeedDocument
from seedrail_contracts.rpc_transport import ProtocolError, send_message
from seedrail_contracts.seed_batches import parse_batch

from ..config.calendar_sources import read_calendars, verify_calendars
from ..config.config_rules import check_source
from ..config.preview_runner import run_preview
from ..identity.folder_access import DeskIdentity, template_path
from .seed_delivery import SeedDelivery
from .seed_registry import read_publication


async def inspect_successor(
    delivery: SeedDelivery, user: DeskIdentity, eid: int, source: str
) -> dict[str, Any]:
    """Resolve the exact parent attempt without sending a command or reconciling requests.

    :param delivery: Authenticated Scheduler transport and journal.
    :param user: Current read scopes.
    :param eid: Pinned execution.
    :param source: Runtime identity observed by the operator.
    :returns: An explicitly labelled forecast, absence or actual receipt.
    :raises ProtocolError: Stale runtime, invalid target or missing scope.
    """
    runtime = await delivery.read_links()
    if runtime["source"] != source:
        raise ProtocolError("runtime_changed")
    link = next((i for i in runtime["items"] if eid in i["attempts"]), None)
    if not link or not (link["submission"] or "").startswith("desk."):
        raise ProtocolError("unknown_execution", 404)
    user.require_access("read_formal", tuple(link["scope"]))
    db = delivery.db
    parent = link["submission"][5:]
    row = db.execute("SELECT info FROM seed_runs WHERE id=?", (parent,)).fetchone()
    if not row:
        raise ProtocolError("unknown_execution", 404)
    info = json.loads(row[0])
    if info["runtime_source"] != source:
        raise ProtocolError("runtime_changed")
    user.require_access("read_formal", tuple(info["scope"]))
    template = info["template"]
    target = info["target"]
    child = sha256(json.dumps([None, parent, str(eid)]).encode()).hexdigest()
    result: dict[str, Any] = dict(
        day=target, source=source, origin=info["official"], items=[], kind="actual"
    )
    saved = db.execute(
        "SELECT info,status FROM seed_runs WHERE id=? UNION ALL SELECT info,'skipped' FROM continuation_skips WHERE id=?",
        (child, child),
    ).fetchone()
    if saved:
        detail = json.loads(saved[0])
        user.require_access("read_formal", tuple(detail["scope"]))
        result.update(status=saved[1], reason=detail["reason"], official=detail["official"])
        if saved[1] != "skipped":
            if detail["runtime_source"] != source:
                raise ProtocolError("runtime_changed")
            try:
                receipt = (
                    await send_message(delivery.client, delivery.peer, "management/seeds/" + child)
                ).json()
                if receipt["source"] != source:
                    raise ProtocolError("runtime_changed")
                result["items"] = [
                    dict(
                        key=t["key"],
                        version=t["task_instance_version"],
                        status=t["status"],
                        reason=t["reason"],
                    )
                    for t in receipt["items"]
                ]
            except httpx.HTTPError:
                result.update(status="pending" if saved[1] != "rejected" else "rejected")
        return result
    if not link["current"] or link["active"] != eid or link["busy"]:
        return dict(result, status="no_receipt")
    path = template_path(db, template)
    user.require_access("read_formal", path)
    active = read_publication(db, template)
    result.update(kind="forecast", status="inactive_group")
    if not active:
        return result
    result.update(official=active["official"])
    report = await asyncio.to_thread(
        run_preview,
        template=template,
        source=check_source(active["source"]),
        publications=read_calendars(db),
        day=target,
        parameters=info["parameters"],
    )
    if active != read_publication(db, template) or path != template_path(db, template):
        raise ProtocolError("main_changed")
    verify_calendars(db, [report])
    if "error" in report:
        return dict(result, status="invalid_expression")
    if report.get("enabled", True):
        preview = report["preview"]
        group = preview["group"]
        document = SeedDocument(
            parse_batch(
                json.dumps(
                    dict(
                        format_version=1,
                        scope=path,
                        seed_id="preview",
                        as_of_date=target,
                        task_group_template_id=template,
                        task_group_id=group,
                        template=active["version"],
                        parameters=list(preview["parameters"].items()),
                        tasks=preview["tasks"],
                    )
                )
            )
        )
        access = {k: sorted(user.allowed_folders(k)) for k in ("task_view", "read_temporary")}
        try:
            changes = (
                await send_message(
                    delivery.client,
                    delivery.peer,
                    "management/forecast?" + urlencode(dict(access=json.dumps(access))),
                    document,
                )
            ).json()
        except httpx.HTTPError as exc:
            raise ProtocolError("scheduler_unavailable", 503) from exc
        if (
            changes["source"] != source
            or active != read_publication(db, template)
            or path != template_path(db, template)
        ):
            raise ProtocolError("forecast_changed")
        verify_calendars(db, [report])
        result.update(
            status="existing_seeder" if changes["keep"] else "planned",
            group=group,
            items=changes["items"],
            revision=changes["revision"],
        )
    return result
