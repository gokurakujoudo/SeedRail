"""Keep historical date summaries within the Scheduler's dependency grants."""

from collections import defaultdict
from typing import Any


def visible_days(
    records: dict[str, dict[str, Any]], items: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Project only references from authorized candidate trees for each business day.

    :param records: Private daily inputs used for confirmation and registration.
    :param items: Scheduler comparisons for the same date range and principal.
    :returns: Detached summaries ready for the separate calendar publication check.
    """
    restricted: dict[str, set[str]] = defaultdict(set)
    for row in items:
        if (after := row["after"]) and after["restricted"]:
            restricted[row["day"]].add(after["task_id"])

    result: list[dict[str, Any]] = []
    for record in records.values():
        info = record["info"]
        summary = {key: info[key] for key in ("day", "group", "target", "omitted")}
        summary.update(warnings=info["warnings"], calendar_sources=list(info["calendar_sources"]))
        hide_references(summary, restricted[info["day"]])
        result.append(summary)
    return result


def hide_references(summary: dict[str, Any], hidden: set[str]) -> None:
    """Remove every copy of a warning from a restricted dependency tree.

    :param summary: Response for one group and business day.
    :param hidden: Local names whose proposed dependency trees are unavailable.
    :returns: None. Retain source details only when a visible target still refers to them.
    """
    if not hidden:
        return
    summary["warnings"] = [w for w in summary.get("warnings", []) if w["task"] not in hidden]
    sources: list[dict[str, Any]] = []
    for source in summary.get("calendar_sources", []):
        targets = [w for w in source["targets"] if w["task"] not in hidden]
        if targets:
            sources.append(dict(source, targets=targets))
    summary["calendar_sources"] = sources


def restrict_receipt(run: dict[str, Any], runtime: dict[str, Any]) -> None:
    """Recheck every reference for a scoped reader of a stored registration.

    :param run: Decoded public registration record, also used as the series link if active.
    :param runtime: Current Scheduler snapshot, possibly from a previous software version.
    :returns: None. Withhold details when the original submission cannot be verified.
    """
    visible: set[str] = set()
    if run["runtime_source"] == runtime["source"]:
        visible.update(runtime.get("references", {}).get("desk." + run["origin"], ()))
    names = {warning["task"] for warning in run.get("warnings", [])}
    names.update(
        warning["task"]
        for source in run.get("calendar_sources", [])
        for warning in source["targets"]
    )
    if run["seeder"].get("depends") and "seeder" not in visible:
        run["seeder"].update(depends=None, restricted=True)
        names.add("seeder")
    hide_references(run, names - visible)
