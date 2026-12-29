"""Build the operator's request table from authorized receipts only."""

import json
from datetime import datetime
from typing import Any

from fastapi import Request
from pydantic import AwareDatetime, BaseModel, Field
from seedrail_contracts.management_messages import OperatorCommand
from seedrail_contracts.rpc_transport import ProtocolError

from ..identity.access_store import DeskIdentity
from ..seeding.seed_delivery import status_rank
from .desk_actions import DeskActions
from .recovery_actions import route_recovery


class HistoryFilter(BaseModel):
    """Validate the request window before scanning the operator's own history."""

    start: AwareDatetime | None = None
    end: AwareDatetime | None = None
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=100, ge=1, le=200)
    sort: str = Field(
        default="at",
        pattern="^(at|target|as_of_date|action|status|version|execution_number|request_id)$",
    )
    order: str = Field(default="desc", pattern="^(asc|desc)$")
    as_of_date: str = ""
    q: str = ""
    action: str = ""
    status: str = ""
    request_id: str = ""

    def matches_row(self, row: dict[str, Any]) -> bool:
        """Match a date or task inside a multi-day receipt without searching secrets.

        :param row: Authorized summary and optional per-task details.
        :returns: Whether the row satisfies every supplied condition.
        """
        if any(
            value and value != row[name]
            for name, value in (
                ("action", self.action),
                ("status", self.status),
                ("request_id", self.request_id),
            )
        ):
            return False
        at = datetime.fromisoformat(row["at"])
        if (self.start and at < self.start) or (self.end and at >= self.end):
            return False
        keys = [row["key"], *(item["key"] for item in row.get("items", []))]
        return (
            not self.as_of_date
            or self.as_of_date in row.get("days", ())
            or any(k["as_of_date"] == self.as_of_date for k in keys)
        ) and (
            self.q.casefold() in row["request_id"].casefold()
            or any(self.q.casefold() in k["task_instance_id"].casefold() for k in keys)
        )

    def sort_key(self, row: dict[str, Any]) -> tuple[Any, str]:
        """Compare numeric fields numerically and break ties by request ID.

        :param row: Visible request summary.
        :returns: Stable sorting key.
        """
        value = row.get(self.sort)
        if self.sort == "target":
            value = row["key"]["task_instance_id"]
        elif self.sort == "as_of_date":
            value = row["key"]["as_of_date"]
        elif self.sort == "at":
            value = datetime.fromisoformat(row["at"])
        return (-1 if value is None else value, row["request_id"])


class RequestHistory(DeskActions):
    """Collect personal command, manual Seed and cascade receipts."""

    def read_commands(self, user: DeskIdentity) -> list[dict[str, Any]]:
        """Resolve the stop monitor without returning stored command arguments.

        :param user: Verified operator.
        :returns: Personal receipts still visible under the current grants.
        """
        rows = self.db.execute(
            """SELECT requests.*,stop_watch.id AS watching, times.at FROM requests
               LEFT JOIN stop_watch USING(actor,id)
               JOIN (SELECT request_id id,MIN(at) at FROM audit_events WHERE principal=?
                   AND operation NOT IN ('cascade','seed') GROUP BY request_id) times USING(id)
               WHERE actor=?""",
            (user.principal, user.principal),
        )
        items: list[dict[str, Any]] = []
        for row in rows:
            cmd = OperatorCommand.model_validate_json(row["command"])
            if not user.allows_access(
                "read_temporary" if cmd.one_off else "read_formal", cmd.scope
            ):
                continue
            result = json.loads(row["receipt"] or "{}")
            status = result.get("status", "pending_lookup")
            if status == "stopping" and not row["watching"]:
                status = "stop_resolved"
            key = cmd.get_key()
            items.append(
                dict(
                    kind="operation",
                    request_id=cmd.request_id,
                    at=row["at"],
                    key=dict(task_instance_id=key.task_instance_id, as_of_date=str(key.as_of_date)),
                    source=cmd.source,
                    action=cmd.control.action if cmd.control else "temporary",
                    version=result.get(
                        "version", cmd.control.expected_version if cmd.control else 0
                    ),
                    status=status,
                    execution_id=result.get("execution_id"),
                    execution_number=result.get("execution_number"),
                )
            )
        return items

    def read_seeds(self, user: DeskIdentity) -> list[dict[str, Any]]:
        """Group manual submissions by batch and preserve their exact business dates.

        :param user: Verified operator.
        :returns: Visible manual Seeds with sanitized per-task choices.
        """
        rows = self.db.execute(
            """SELECT id,status,info FROM seed_runs
          WHERE json_extract(info,'$.parent_execution') IS NULL
          AND json_extract(info,'$.actor')=? ORDER BY json_extract(info,'$.day')""",
            (user.principal,),
        )
        batches: dict[str, dict[str, Any]] = {}
        for row in rows:
            info = json.loads(row["info"])
            if not user.allows_access("task_execute", info["scope"]):
                continue
            day = info["day"]
            batch = batches.setdefault(
                info.get("batch", row["id"]),
                dict(
                    kind="seed",
                    batch=info.get("batch", row["id"]),
                    action="seed",
                    request_id=info.get("request_id", row["id"]),
                    at=info["created"],
                    key=dict(task_instance_id=info["group"], as_of_date=day),
                    source=info.get("runtime_source", ""),
                    version=info.get("official"),
                    status=row["status"],
                    days=[],
                    items=[],
                ),
            )
            batch["status"] = max(batch["status"], row["status"], key=status_rank)
            batch["days"].append(day)
            if day != batch["key"]["as_of_date"]:
                batch["end_day"] = day
            for item in info.get("actions", []):
                if not user.allows_access("task_execute", item.get("scope") or info["scope"]):
                    continue
                batch["items"].append(
                    dict(
                        key=dict(task_instance_id=item["task"], as_of_date=day),
                        choice=item["choice"],
                        reason=item.get("reason"),
                        state=item.get("state"),
                        version=item.get("version"),
                        target=item.get("target"),
                        execution_id=item.get("execution"),
                        execution_number=item.get("execution_number"),
                        latest_ever_dispatched=item.get("latest_ever_dispatched"),
                        requires_worker_stop=item.get("requires_worker_stop"),
                    )
                )
        return list(batches.values())

    async def list_requests(self, user: DeskIdentity, request: Request) -> dict[str, object]:
        """Filter after authorization and before pagination across all three sources.

        :param user: Verified caller.
        :param request: Query parameters and current grants.
        :returns: Page, total count and a warning when the Scheduler cannot answer.
        :raises ValueError: The supplied query is malformed.
        """
        query = HistoryFilter.model_validate(dict(request.query_params))
        partial = False
        items = self.read_commands(user) + self.read_seeds(user)
        if (
            user.allowed_folders("task_execute")
            and self.db.execute(
                "SELECT 1 FROM audit_events WHERE principal=? AND operation='cascade' LIMIT 1",
                (user.principal,),
            ).fetchone()
        ):
            try:
                history = await route_recovery(self, request, user)
                for batch in history["items"]:
                    days = sorted({item["key"]["as_of_date"] for item in batch["items"]})
                    first = min(
                        (item["key"] for item in batch["items"]), key=lambda key: key["as_of_date"]
                    )
                    items.append(
                        dict(
                            batch,
                            kind="cascade",
                            action="cascade",
                            key=first,
                            end_day=days[-1] if len(days) > 1 else None,
                        )
                    )
            except ProtocolError:
                partial = True
        visible = sorted(
            filter(query.matches_row, items), key=query.sort_key, reverse=query.order == "desc"
        )
        return dict(
            total=len(visible),
            items=visible[query.offset : query.offset + query.limit],
            partial=partial,
        )
