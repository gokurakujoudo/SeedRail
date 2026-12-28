"""Read scheduler health without clearing timers or advancing hook subscriptions."""

from datetime import datetime
from typing import Any

from seedrail_contracts.dependency_order import iterate_targets
from seedrail_contracts.task_definitions import TaskState
from seedrail_scheduler.domain.execution_records import DependencyVerdict, TaskInstance

from .runtime_access import RuntimeAccess


def find_reason(reader: RuntimeAccess, task: TaskInstance) -> str:
    """Explain a current hold using the engine decision, without simulating a step.

    :param reader: Authorized runtime observation.
    :param task: Current version with execution detail access.
    :returns: Stable reason category, or an empty string for non-waiting tasks.
    """
    engine = reader.engine
    key = task.spec.key
    last = engine.executions[task.attempts[-1]]
    if task.active_id and (last.stop_reason or last.worker and key in engine.switching):
        return "stopping"
    if key in engine.switching:
        return "switching"
    if task.state == TaskState.WAIT_TIME:
        return "retry" if task.retry_at else "earliest"
    if task.state == TaskState.WAIT_DEPENDENCY:
        upstream = list(iterate_targets(task.spec.depends))
        if any(not reader.permits_key(parent) for parent in upstream):
            return "unknown"
        if any(parent in engine.switching for parent in upstream):
            return "switching"
        if task.decision and task.decision.verdict == DependencyVerdict.IMPOSSIBLE:
            return "impossible"
        return "missing" if any(p not in engine.tasks for p in upstream) else "dependency"
    if task.state == TaskState.READY:
        if last.worker:
            return "accepted" if last.accepted_at else "dispatch"
        if "" not in reader.grants["task_view"] or not engine.workers:
            return "unknown"
        return (
            "capacity" if any(task.spec.tags <= w.tags for w in engine.workers.values()) else "tags"
        )
    return ""


def read_scheduler(reader: RuntimeAccess, now: datetime) -> dict[str, Any] | None:
    """Count live timers, unacknowledged commands and filtered hook backlog.

    :param reader: Management caller with verified grants.
    :param now: Observation time, independent of the scheduler clock.
    :returns: Global service measurements only for root monitors.
    :raises sqlite3.Error: The journal could not be queried.
    """
    if "" not in reader.grants["task_view"]:
        return None
    engine = reader.engine
    backlog = engine.operations.db.execute("""
        SELECT o.subscription, count(e.event_id) FROM hook_offsets o
        LEFT JOIN hook_events e ON e.event_id>coalesce(o.event_id,0)
          AND instr(','||o.topics||',', ','||e.topic||',')>0
        GROUP BY o.subscription ORDER BY o.subscription""")
    return dict(
        engine.overview.read_timings(),
        **engine.count_pending(now),
        cycle=reader.view.driver.last_cycle,
        hooks=dict(backlog),
        dispatches=len(engine.list_pending_dispatches()),
    )


def read_hosts(reader: RuntimeAccess, related: set[str]) -> list[dict[str, Any]]:
    """Return exact current node health only to root viewers.

    :param reader: Access to heartbeat facts, never a lease extension.
    :param related: Worker names observed in permitted assignments.
    :returns: Configured hosts or the local user's own related hosts.
    :raises sqlite3.Error: A Worker reservation could not be read.
    """
    full = "" in reader.grants["task_view"]
    result: list[dict[str, Any]] = []
    for name in reader.view.names:
        if full or name in related:
            health = reader.view.read_worker(name)
            if not full:
                health = {k: health[k] for k in ("name", "connected", "heartbeat")}
            result.append(health)
    return result
