"""Prepare the history response after verifying the Scheduler's signed comparison."""

import json
import sqlite3
from typing import Any

from seedrail_contracts.rpc_transport import ProtocolError

from ..config.calendar_visibility import restrict_calendars
from ..identity.folder_access import DeskIdentity
from ..reviews.release_effects import history_effects
from .history_visibility import visible_days


def check_stop_support(review: dict[str, Any]) -> None:
    """Keep old runtime replies from silently reporting no dispatch risk.

    :param review: Private Scheduler comparison.
    :returns: None.
    :raises ProtocolError: At least one row has no reliable stop assessment.
    """
    if not review.get("observed_at") or any(
        type(row.get("requires_worker_stop")) is not bool for row in review["items"]
    ):
        raise ProtocolError("history_upgrade_required")


def parameter_text(parameters: dict[str, Any]) -> str:
    """Keep exact numeric spelling and JSON value types on the way to the browser.

    :param parameters: Authorized typed group parameters.
    :returns: Stable JSON object text independent of key ordering.
    """
    return json.dumps(parameters, sort_keys=True, ensure_ascii=False)


def describe_review(
    db: sqlite3.Connection,
    user: DeskIdentity,
    review: dict[str, Any],
    records: dict[str, dict[str, Any]],
    version: sqlite3.Row,
    history: dict[str, Any],
) -> None:
    """Attach display-only context without changing the signed rows or private journal.

    :param db: Configuration and authorization journal.
    :param user: Operator after the final grant check.
    :param review: Authorized comparison response.
    :param records: One privately evaluated document per business day.
    :param version: Active main and its activation revision.
    :param history: Locked registration metadata or an empty mapping for manual input.
    :returns: None. Only the response is enriched.
    :raises sqlite3.Error: Cannot check a referenced calendar.
    """
    review["context"] = dict(
        official=version["official"],
        sequence=version["sequence"],
        origin_day=history.get("day"),
        origin_official=history.get("official"),
    )
    days = visible_days(records, review["items"])
    for summary, record in zip(days, records.values(), strict=True):
        summary["parameter_text"] = parameter_text(record["info"]["parameters"])
        restrict_calendars(db, user, summary)
    review["days"] = days
    items: list[dict[str, Any]] = []
    for row in review["items"]:
        projected = dict(row, rule_effects=history_effects(row))
        for name in ("before", "after"):
            if values := row[name]:
                projected[name] = dict(values, parameter_text=parameter_text(values["parameters"]))
        items.append(projected)
    review["items"] = items
