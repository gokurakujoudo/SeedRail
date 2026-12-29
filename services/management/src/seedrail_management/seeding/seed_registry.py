"""Persist template activation and the public history of business-day submissions."""

import json
import sqlite3
from typing import Any

from seedrail_contracts.rpc_transport import ProtocolError

from ..config.config_rules import check_disabled


def verify_parent(
    runtime: dict[str, Any], source: str | None, submission: str, execution: int
) -> None:
    """Require the same live Seeder before and after template evaluation.

    :param runtime: Current Scheduler observation.
    :param source: Database that owns the original grant.
    :param submission: Initial registration retained across manual priority changes.
    :param execution: Exact positive execution ID sent by the Worker.
    :returns: None for a currently dispatched Seeder from the expected database.
    :raises ProtocolError: The runtime changed or the authorized attempt is no longer current.
    """
    if source != runtime["source"] or not any(
        item["submission"] == "desk." + submission
        and item["current"]
        and item["active"] == execution
        and item["dispatched"]
        and not item["busy"]
        for item in runtime["items"]
    ):
        raise ProtocolError("seeder_changed")


def select_main(
    db: sqlite3.Connection, template: str, version: str, activate: bool, target: str = ""
) -> None:
    """Publish a current main or stop future continuations atomically.

    :param db: Template write transaction.
    :param template: Permanent group identifier.
    :param version: Main seen by the administrator.
    :param target: Optional historical main snapshot.
    :param activate: Publish this version if true.
    :returns: None.
    :raises ProtocolError: A newer main requires another review.
    :raises sqlite3.Error: Activation could not be saved.
    """
    chosen = target or version
    if not db.execute(
        "SELECT 1 FROM template_versions WHERE template=? AND version=? AND official IS NOT NULL",
        (template, chosen),
    ).fetchone():
        raise ProtocolError("main_changed")
    if not db.execute(
        "UPDATE template_groups SET active=? WHERE template=? AND head=?",
        (activate and chosen == version, template, version),
    ).rowcount:
        raise ProtocolError("main_changed")
    db.execute("DELETE FROM seed_publications WHERE template=?", (template,))
    if activate:
        db.execute("INSERT INTO seed_publications VALUES(?,?)", (template, chosen))
    db.execute(
        "INSERT INTO publication_revision VALUES(?,1) ON CONFLICT(template) DO UPDATE SET sequence=sequence+1",
        (template,),
    )


def list_templates(db: sqlite3.Connection) -> list[dict[str, Any]]:
    """List the latest and published main side by side.

    :param db: Private Management database.
    :returns: Template selectors without source text.
    :raises sqlite3.Error: Version metadata could not be read.
    :raises Exception: The active main no longer contains valid LCL.
    """
    templates: list[dict[str, Any]] = []
    for row in db.execute("""SELECT g.template,g.folder_id,g.head,h.official,p.version,v.official AS published,
      v.source,COALESCE(r.sequence,0) AS sequence
      FROM template_groups g JOIN template_versions h ON g.head=h.version
      LEFT JOIN seed_publications p ON g.template=p.template
      LEFT JOIN publication_revision r ON r.template=g.template
      LEFT JOIN template_versions v ON p.version=v.version ORDER BY g.template"""):
        template = dict(row)
        template["disabled"] = check_disabled(template.pop("source") or "")
        templates.append(template)
    return templates


def read_publication(db: sqlite3.Connection, template: str) -> sqlite3.Row | None:
    """Resolve an immutable file together with the active pointer's revision.

    :param db: Local template library.
    :param template: Group template identifier.
    :returns: Published version or no row for an inactive group.
    :raises sqlite3.Error: The library is unavailable.
    """
    row: sqlite3.Row | None = db.execute(
        """SELECT v.*, COALESCE(r.sequence,0) AS sequence FROM template_versions v
        JOIN seed_publications p ON v.version=p.version
        LEFT JOIN publication_revision r ON r.template=p.template WHERE p.template=?""",
        (template,),
    ).fetchone()
    return row


def collect_series(
    db: sqlite3.Connection,
    items: list[dict[str, Any]],
    allowed: set[str] | None = None,
    *,
    runtime_source: str,
) -> list[dict[str, Any]]:
    """Join exact Scheduler versions to parameter combinations, including backfills.

    :param db: Management journal.
    :param runtime_source: Identifier of the Scheduler database currently serving requests.
    :param allowed: Granted roots for historical runs.
    :param items: Scheduler history for managed continuations.
    :returns: Newest requests first, with a separate live link per series.
    :raises sqlite3.Error: Cannot read the seed journal.
    """
    instances = {i["submission"]: i for i in items}
    groups: dict[str, dict[str, Any]] = {}
    for row in db.execute("SELECT id,series,info,status FROM seed_runs ORDER BY rowid DESC"):
        info = json.loads(row["info"])
        if allowed is not None and not allowed.intersection(info["scope"]):
            continue
        if allowed is not None and "actions" in info:
            # A transfer can reference a task originally registered under another desk.
            info["actions"] = [
                action
                for action in info["actions"]
                if allowed.intersection(action.get("scope", info["scope"]))
            ]
        series = row["series"]
        group = groups.setdefault(
            series,
            dict(
                series=series,
                group=info["group"],
                template=info["template"],
                parameters=info["parameters"],
                history=[],
                link=None,
                status="none",
            ),
        )
        # A legacy record with no database ID can be read but never used as a live link.
        live = info.setdefault("runtime_source", None) == runtime_source
        instance = instances.get("desk." + row["id"]) if live else None
        info["seeder"] = {
            k: v for k, v in info["seeder"].items() if k not in ("argv", "env", "cwd")
        }
        info["parameter_literals"] = {
            k: str(v) if isinstance(v, bool) else json.dumps(v, ensure_ascii=False)
            for k, v in info["parameters"].items()
        }
        run = dict(info, origin=row["id"], status=row["status"], instance=instance)
        group["history"].append(run)
        if not live or not info["include"] or row["status"] == "rejected":
            continue
        if group["link"] is None or group["link"]["day"] < info["day"]:
            group.update(link=run, parameters=info["parameters"], status="broken")
            if instance and instance["current"] and instance["active"]:
                group.update(
                    link=run, status="paused" if instance["state"] == "Paused" else "active"
                )
            elif row["status"] in {"waiting", "pending"}:
                group.update(link=run, status="waiting")
    return list(groups.values())
