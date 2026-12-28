"""Aggregate real process observations by their physical UTC minute."""

from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from seedrail_scheduler.domain.execution_records import TaskExecution

from .runtime_access import RuntimeAccess


def read_flow(
    reader: RuntimeAccess, attempts: list[TaskExecution], now: datetime
) -> dict[str, Any] | None:
    """Measure accepted execution evidence independently of current task status.

    :param reader: Runtime reader already used to authorize each historical version.
    :param attempts: Visible attempts from versions inside the selected business range.
    :param now: End of the sixty-minute wall-clock range, inclusive.
    :returns: Scope totals and minute counts, absent for status-only viewers.
    """
    if not (reader.grants["read_formal"] or reader.grants["read_temporary"]):
        return None
    last = now.astimezone(UTC).replace(second=0, microsecond=0)
    starts: Counter[datetime] = Counter()
    ends: Counter[datetime] = Counter()
    unknown = interrupted = replaced = 0
    delays: list[float] = []
    index = reader.engine.overview
    for attempt in attempts:
        eid = attempt.execution_id
        replaced += eid in index.replaced
        fact = attempt.observation
        uncertain = eid in reader.view.driver.invalid_times
        if not fact:
            unknown += uncertain
            continue
        unknown += (
            uncertain or fact.reason == "lost" or (not fact.started_at and fact.reason == "logs")
        )
        if not fact.started_at:
            continue
        starts[fact.started_at.astimezone(UTC).replace(second=0, microsecond=0)] += 1
        # A lost report timestamps recovery, not the moment the process tree stopped.
        if fact.finished_at and fact.reason != "lost":
            ends[fact.finished_at.astimezone(UTC).replace(second=0, microsecond=0)] += 1
            delays.append((index.receipts[eid] - fact.finished_at).total_seconds())
            interrupted += fact.reason == "interrupt"
    return dict(
        started=starts.total(),
        finished=ends.total(),
        interrupted=interrupted,
        replaced=replaced,
        unknown=unknown,
        delay_seconds=max(delays, default=None),
        minutes=[
            dict(at=at, started=starts[at], finished=ends[at])
            for at in (last - timedelta(minutes=n) for n in reversed(range(60)))
        ],
    )
