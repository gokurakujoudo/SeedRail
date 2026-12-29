"""Produce one permission-filtered overview from a committed scheduler observation."""

from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

from fastapi import Depends
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.task_definitions import TaskState
from seedrail_scheduler.domain.execution_records import TaskExecution, TaskInstance

from .overview_flow import read_flow
from .overview_health import find_reason, read_hosts, read_scheduler
from .overview_recoveries import read_recoveries
from .runtime_access import RuntimeAccess
from .runtime_views import RuntimeViews


@dataclass(frozen=True)
class OverviewQuery:
    """Select a business range independently of wall-clock throughput buckets.

    :param access: Verified Management grants.
    :param start: Inclusive first business day.
    :param end: Inclusive last business day.
    :param folder: Optional ancestor ID inside the authorized area.
    :param mode: List selection, independent of aggregate totals.
    :param value: Exact state or waiting reason when filtering.
    :param offset: Number of visible matches to skip.
    :param recovery: One opaque batch ID to expand without returning unrelated details.
    :param recovery_offset: Number of accessible repair summaries to skip.
    """

    access: str
    start: date
    end: date
    folder: str = ""
    mode: Literal["pending", "outside", "all", "state", "reason"] = "pending"
    value: str = ""
    offset: int = 0
    recovery: str = ""
    recovery_offset: int = 0

    def includes_version(self, task: TaskInstance) -> bool:
        """Check frozen ancestry rather than current template location.

        :param task: Version carrying the registered folder chain.
        :returns: True if the version falls inside the selected directory.
        """
        return not self.folder or bool(task.source and self.folder in task.source.scope)

    def matches_row(self, row: dict[str, Any], inside: bool) -> bool:
        """Select the incident queue or the requested drill-down.

        :param row: Authorized task details.
        :param inside: Whether the business date belongs to the selected range.
        :returns: True for rows matching the list selection.
        """
        if self.mode in ("pending", "outside"):
            return bool(row.get("incident")) and inside == (self.mode == "pending")
        return inside and (self.mode == "all" or row.get(self.mode) == self.value)


def observe_runtime(view: RuntimeViews, query: OverviewQuery, at: datetime) -> dict[str, Any]:
    """Apply version permissions before counters, trend buckets, search and pagination.

    :param view: Live single-writer runtime. This projection never yields to another frame.
    :param query: Validated desk filters.
    :param at: Observation time.
    :returns: Full filtered totals with a bounded deterministic queue page.
    :raises ProtocolError: Range or permission is invalid.
    :raises sqlite3.Error: Reading operational metadata failed.
    """
    if query.end < query.start or min(query.offset, query.recovery_offset) < 0:
        raise ProtocolError("invalid_overview_range", 422)
    engine = view.engine
    reader = RuntimeAccess(view, query.access)
    if not (reader.grants["task_view"] or reader.grants["read_temporary"]):
        raise ProtocolError("access_denied", 403)
    reader.load_owners()
    rows: list[dict[str, Any]] = []
    states = dict.fromkeys(TaskState, 0)
    reasons: Counter[str] = Counter()
    attempts: list[TaskExecution] = []
    hosts = read_hosts(reader, query.folder)
    continuations: list[dict[str, Any]] = []
    pending = outside = 0
    for key, current in engine.tasks.items():
        inside = query.start <= key.as_of_date <= query.end
        versions = {
            t.task_instance_version
            for t in engine.versions[key]
            if query.includes_version(t) and reader.permits_task(t, detail=True)
        }
        for index in versions:
            task = engine.versions[key][index]
            if task.source and task.spec.task_id == "seeder":
                continuations.append(
                    dict(
                        submission=task.source.submission_id,
                        current=task is current,
                        active=bool(task.active_id),
                        state=task.state,
                    )
                )
            if inside:
                attempts.extend(engine.executions[eid] for eid in task.attempts)
        if not query.includes_version(current) or not reader.permits_task(current):
            continue
        row: dict[str, Any] = dict(key=key, state=current.state)
        if inside:
            states[current.state] += 1
        if current.task_instance_version in versions:
            alerts = [
                (when, state)
                for version, when, state in engine.overview.alerts.get(key, ())
                if version in versions
            ]
            if alerts:
                row.update(first=alerts[0][0], incident=alerts[-1][1], occurrences=len(alerts))
                pending += inside
                outside += not inside
            reason = find_reason(reader, current, hosts)
            version = current.task_instance_version
            row.update(
                version=version,
                reason=reason,
                state_changed_at=engine.state_changed_at.get((key, version)),
            )
            if inside and reason:
                reasons[reason] += 1
        if query.matches_row(row, inside):
            rows.append(row)
    rows.sort(key=lambda r: (r.get("first", at), r["key"]))
    return dict(
        source=engine.source,
        revision=engine.read_revision(),
        observed_at=at,
        start=query.start,
        end=query.end,
        folder=query.folder,
        states=states,
        reasons=dict(reasons),
        pending=pending,
        outside=outside,
        total=len(rows),
        items=rows[query.offset : query.offset + 50],
        continuations=continuations,
        flow=read_flow(reader, attempts, at),
        workers=hosts,
        recoveries=read_recoveries(reader, query.folder, query.recovery, query.recovery_offset),
        scheduler=read_scheduler(reader, at),
    )


class OverviewRoutes:
    """Bind observation requests to the existing, authenticated peer service."""

    def __init__(self, view: RuntimeViews) -> None:
        """Share the scheduler's current runtime reader.

        :param view: Existing Management projection.
        :returns: None.
        """
        self.view = view

    async def read_overview(self, query: Annotated[OverviewQuery, Depends()]) -> dict[str, Any]:
        """Sample once without awaiting independent sources or changing the scheduler.

        :param query: Authorized filters supplied by Management.
        :returns: UTC-stamped totals and in-scope drill-down.
        :raises ProtocolError: Invalid filters or missing permissions.
        """
        return observe_runtime(self.view, query, datetime.now(UTC))
