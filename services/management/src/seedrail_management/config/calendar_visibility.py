"""Apply the current reader's folder grants to returned calendar observations."""

import sqlite3
from collections.abc import Iterator
from functools import cache
from typing import Any

from ..identity.folder_access import VIEW, DeskIdentity, folder_path


def iter_reports(payload: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Visit only simulation results, never arbitrary command parameters or sample inputs.

    :param payload: A newly decoded editor preview, private trial or full review.
    :yields: Direct preview and both sides of formal and shared scenarios.
    """
    yield payload
    pairs = list(payload.get("results", []))
    for review_round in payload.get("rounds", []):
        for check in review_round["checks"]:
            pairs.extend(check["results"])
        for event in review_round["events"]:
            if "result" in event["data"]:
                pairs.append(event["data"]["result"])
    for pair in pairs:
        yield pair["before"]
        yield pair["after"]


def restrict_calendars(db: sqlite3.Connection, user: DeskIdentity, payload: dict[str, Any]) -> None:
    """Redact private publication details in the response after verification and archival.

    :param db: Management's current template and folder library.
    :param user: Identity checked again after asynchronous evaluation.
    :param payload: Fresh response objects only. Persisted evidence remains intact.
    :returns: None. A restricted source retains the caller's dependency names and dates.
    :raises sqlite3.Error: Current folder ownership could not be determined.
    """

    @cache
    def hide_source(template: str) -> bool:
        """Resolve each referenced template once per response.

        :param template: ID explicitly referenced by the downstream configuration.
        :returns: Whether an existing template is outside the current view grant.
        :raises sqlite3.Error: The template registry cannot be read.
        """
        row = db.execute(
            "SELECT folder_id FROM template_groups WHERE template=?", (template,)
        ).fetchone()
        return row is not None and not user.allows_access(VIEW, folder_path(db, row[0]))

    for report in iter_reports(payload):
        for index, source in enumerate(report.get("calendar_sources", [])):
            if hide_source(source["template"]):
                report["calendar_sources"][index] = dict(
                    template=source["template"],
                    group=source["group"],
                    targets=source["targets"],
                    restricted=True,
                )
        for problem in report.get("unavailable", []):
            if hide_source(problem["template"]):
                problem["reason"] = "restricted"
