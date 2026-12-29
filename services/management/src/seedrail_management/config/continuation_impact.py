"""Evaluate saved Seeder destinations against proposed identity rules without dispatching."""

import asyncio
import json
import sqlite3
from collections import defaultdict
from typing import Any

from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.seed_series import render_group

from ..identity.folder_access import DeskIdentity
from .preview_runner import run_preview


def map_identity(template: str, proposal: dict[str, Any], inputs: dict[str, Any]) -> dict[str, Any]:
    """Preserve ordered typed identity and reject mismatches instead of guessing defaults.

    :param template: Fixed template identifier.
    :param proposal: Target metadata from the isolated Seeder.
    :param inputs: Effective arguments pinned to the original request.
    :returns: Rendered group key or named input problems.
    """
    if not proposal.get("enabled"):
        return dict(problem=proposal.get("error", "disabled"))
    fields = proposal["parameters"]
    values: dict[str, object] = {}
    problems: list[str] = []
    for name, spec in fields.items():
        value = inputs.get(name, spec["default"])
        # Automatic continuation uses the same JSON conversion as simulate_group.
        if type(value) is int and spec["type"] == "float":
            try:
                value = float(value)
            except OverflowError:
                problems.append(name + " · outside float range")
                continue
        if value is None:
            problems.append(name + " · missing")
        elif type(value).__name__ != spec["type"]:
            problems.append(name + " · expected " + spec["type"])
        else:
            values[name] = value
    problems.extend(name + " · removed" for name in inputs if name not in fields)
    if problems:
        return dict(problem=", ".join(problems))
    return dict(
        after=render_group(template, tuple(values[k] for k in proposal["identity_parameters"]))
    )


async def trace_successors(
    db: sqlite3.Connection,
    user: DeskIdentity,
    template: str,
    proposal: dict[str, Any],
    runtime: dict[str, Any],
    publications: dict[str, dict[str, Any]],
    visible: set[str],
) -> None:
    """Match each live parent to its own frozen parameters and destination business day.

    :param db: Management ledger.
    :param user: Caller with execution access to the changed template.
    :param template: Group being reviewed.
    :param proposal: Proposed identity metadata, including disabled or invalid results.
    :param runtime: Authorized candidates, dispatch evidence and parent observations.
    :param publications: Temporary calendar context with the proposal substituted.
    :param visible: Active downstream templates with accessible static references.
    :returns: None. Replaces internal submission keys with operator-facing impact rows.
    :raises sqlite3.Error: Private Seed history could not be read.
    """
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    future: list[dict[str, Any]] = []
    runtime["future"] = future
    for parent in runtime.pop("parents"):
        target = parent["template"]
        submission = parent.pop("submission") or ""
        if target != template and target not in visible:
            continue
        row = db.execute(
            "SELECT info FROM seed_runs WHERE id=?", (submission.removeprefix("desk."),)
        ).fetchone()
        info: dict[str, Any] = json.loads(row[0]) if row else {}
        if (
            not submission.startswith("desk.")
            or info.get("runtime_source") != runtime["source"]
            or info.get("template") != target
            or not user.allows_access("read_formal", tuple(info["scope"]))
        ):
            future.append(dict(parent, problem="missing_source"))
            continue
        day = info["target"]
        item = dict(parent, day=day)
        if target == template:
            item.update(map_identity(template, proposal, info["parameters"]))
            if "after" in item:
                groups[item["after"], day].append(item)
        else:
            try:
                report = await asyncio.to_thread(
                    run_preview,
                    template=target,
                    source=publications[target]["source"],
                    day=day,
                    parameters=info["parameters"],
                    publications=publications,
                )
                item["targets"] = [
                    w for w in report["warnings"] if w["target"].startswith(template + "(")
                ]
            except ProtocolError, KeyError:
                item["problem"] = "unverified"
        future.append(item)
    for records in groups.values():
        if len(records) > 1:
            for record in records:
                record["conflict"] = (
                    "possible"
                    if record["paused"] or sum(not r["paused"] for r in records) < 2
                    else "confirmed"
                )
