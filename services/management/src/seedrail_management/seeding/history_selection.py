"""Record an operator's historical task choices without preserving command arguments."""

from typing import Any

from seedrail_contracts.rpc_transport import ProtocolError


def prepare_selection(
    records: dict[str, dict[str, Any]],
    items: list[dict[str, Any]],
    selected: tuple[str, ...],
) -> None:
    """Persist which overlapped rows were skipped even if the response is lost.

    :param records: Private metadata indexed by daily submission.
    :param items: Current trusted comparison.
    :param selected: Explicitly selected replacements.
    :returns: None. Metadata is updated before commit.
    :raises ProtocolError: The selection is invalid or its start window is inverted.
    """
    by_day = {r["info"]["day"]: r["info"] for r in records.values()}
    available = {i["key"] for i in items if i["decision"] == "choose"}
    if len(set(selected)) != len(selected) or set(selected) - available:
        raise ProtocolError("invalid_selection", 422)
    for info in by_day.values():
        info.update(count=0, include=False, actions=[])
    for item in items:
        details = by_day[item["day"]]
        choice = (
            "added"
            if item["version"] is None
            else "replaced"
            if item["decision"] == "replace" or item["key"] in selected
            else "kept"
        )
        version: int | None = item["version"]
        target = 0 if version is None else version + int(choice == "replaced")
        details["actions"].append(
            dict(
                task=item["task"],
                scope=item["origin_scope"],
                version=version,
                choice=choice,
                worker=item["worker"],
                sequence=item.get("sequence"),
                current_priority=item.get("current_priority"),
                latest_ever_dispatched=item.get("latest_ever_dispatched"),
                requires_worker_stop=item.get("requires_worker_stop"),
                execution=item["latest_execution_id"],
                execution_number=item["execution_number"],
                state=item["state"],
                outcome=item["outcome"],
                decision=item["decision"],
                reason=item["reason"],
                target=target,
            )
        )
        if choice != "kept":
            if item["invalid_window"]:
                raise ProtocolError("inverted_window", 422)
            if item["after"]["task_id"] == "seeder":
                details["include"] = True
            else:
                details["count"] += 1
