"""Keep the selected task list separate from approval to replace existing jobs."""

import json
import sqlite3
from typing import Any

from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.seed_series import identify_series

from .seed_inputs import SeedSelection


def bind_origin[T: SeedSelection](db: sqlite3.Connection, item: T, scope: tuple[str, ...]) -> T:
    """Load a replay from the journal without round-tripping its numbers through JavaScript.

    :param db: Management registration journal.
    :param item: Original client selection.
    :param scope: Authorized immutable folder hierarchy.
    :returns: The request with authoritative typed values for an exact replay.
    :raises ProtocolError: The origin changed, is inaccessible or carries overrides.
    :raises sqlite3.Error: The original registration could not be read.
    """
    if not item.series and not item.origin:
        return item
    record = db.execute(
        "SELECT info FROM seed_runs WHERE series=? AND id=?", (item.series, item.origin)
    ).fetchone()
    if not record or item.parameters or item.expressions:
        raise ProtocolError("series_changed")
    history = json.loads(record["info"])
    if tuple(history["scope"]) != scope or item.template != history["template"]:
        raise ProtocolError("series_changed")
    return item.model_copy(update={"parameters": history["parameters"]})


def check_series(item: SeedSelection, preview: dict[str, Any]) -> str:
    """Prevent changed identity structures or new defaults from altering a replay.

    :param item: Effective inputs including the original typed parameters.
    :param preview: Values after template binding.
    :returns: Stable schedule ID.
    :raises ProtocolError: The active version would change the pinned identity or input values.
    """
    series = identify_series(preview["group"])
    if item.series and (
        item.series != series
        or json.dumps(item.parameters, sort_keys=True)
        != json.dumps(preview["parameters"], sort_keys=True)
    ):
        raise ProtocolError("series_changed")
    return series


def select_names(item: SeedSelection) -> list[str] | None:
    """Validate a manual task scope independently from the replacement checkboxes.

    :param item: Manual selection, including any single-day continuation.
    :returns: Requested local task names, or default scope.
    :raises ProtocolError: An empty or contradictory task list was supplied.
    """
    if item.task_names is None:
        return None
    if not item.task_names or ("seeder" in item.task_names) != item.include:
        raise ProtocolError("invalid_selection", 422)
    return list(item.task_names)


def describe_scope(report: dict[str, Any], include: bool) -> dict[str, Any]:
    """Keep only non-executable scheduling context in preview metadata.

    :param report: Evaluated template fields and selected definitions.
    :param include: Whether this request includes the continuation.
    :returns: Omitted task names, upstream calendar versions and external references.
    """
    selected = {
        t["task_id"] for t in report["preview"]["tasks"] if include or t["task_id"] != "seeder"
    }
    return dict(
        omitted=[name for name in report["task_names"] if name not in selected],
        calendar_sources=report["calendar_sources"],
        warnings=[item for item in report["warnings"] if item["task"] in selected],
    )
