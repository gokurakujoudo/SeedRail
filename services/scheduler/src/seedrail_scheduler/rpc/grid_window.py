"""Resolve centered business dates and authorized gaps for template projections."""

from datetime import date
from typing import Any

from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.task_definitions import TERMINAL_STATES, InstanceKey, TaskState

from .grid_scope import GridScope
from .runtime_access import RuntimeAccess


def center_window(
    reader: RuntimeAccess, center: date, task_id: str, group: str, anchor: str
) -> tuple[date, date]:
    """Use the calendar frozen on the selected version, even after a main switch.

    :param reader: Authorized access to one committed snapshot.
    :param center: Selected business day.
    :param task_id: Selected task, including the group for static navigation.
    :param group: Rendered group for a static grid.
    :param anchor: Task ID for a dependency grid.
    :returns: Fifth preceding and following business days. Commands without
        a recorded calendar use Monday through Friday.
    :raises ProtocolError: The requested origin does not belong to this visible grid.
    """
    task = reader.engine.tasks.get(InstanceKey(task_id, center))
    if (
        not task
        or not reader.permits_task(task)
        or (anchor and task_id != anchor)
        or (group and (not task.source or task.source.task_group_id != group))
    ):
        raise ProtocolError("unknown_instance", 404)
    if task.source:
        dates = {
            n: date.fromisoformat(day)
            for day, n, closed in task.source.business_offsets
            if not closed
        }
        if -5 in dates and 5 in dates:
            return dates[-5], dates[5]
    # A non-trading center (for example, a manual Saturday backfill)
    # needs five open days on *each* side, excluding the center itself.
    weekend = max(0, center.weekday() - 4)
    return (
        date.fromordinal(max(1, center.toordinal() - (4 + weekend if weekend else 7))),
        date.fromordinal(min(date.max.toordinal(), center.toordinal() + (7 - weekend))),
    )


def select_series(scope: GridScope, anchor: str) -> dict[str, set[str]]:
    """Find the authorized rows of a dynamic view, including an entirely future range.

    :param scope: Visible traversal of the selected dates.
    :param anchor: Persistent task ID.
    :returns: Visible logical task IDs per group, excluding private neighbors.
    """
    reader = scope.reader
    tasks = reader.engine.tasks
    if not scope.roots:
        latest = max(
            (k for k in tasks if k.task_instance_id == anchor and reader.permits_key(k)),
            default=None,
        )
        if not latest:
            return {}
        scope = GridScope(reader, [latest], scope.limit)
        scope.trace_links([])
    groups: dict[str, set[str]] = {}
    for key in scope.chosen - scope.masked:
        source = tasks[key].source
        if source:
            groups.setdefault(source.task_group_id, set()).add(key.task_instance_id)
    return groups


def find_handoffs(
    scope: GridScope, group: str, anchor: str, start: date | None, end: date
) -> list[dict[str, Any]]:
    """Stop only at another Seeder and retain manual fills for deduplication.

    :param scope: Authorized grid snapshot.
    :param group: Static group selector.
    :param anchor: Dynamic task selector.
    :param start: Inclusive display start, if specified.
    :param end: Inclusive display end.
    :returns: Internal inputs for Management only. Never pass bindings to the browser.
    """
    reader = scope.reader
    groups: dict[str, set[str]] = {group: set()} if group else select_series(scope, anchor)
    dates: dict[str, dict[date, list[str]]] = {name: {} for name in groups}
    for key, instance in reader.engine.tasks.items():
        if instance.source and instance.source.task_group_id in dates and key.as_of_date <= end:
            registered = dates[instance.source.task_group_id].setdefault(key.as_of_date, [])
            registered.append(key.task_instance_id)
    plans: list[dict[str, Any]] = []
    for name, days in dates.items():
        stop = end
        partial_days: dict[str, list[str]] = {}
        for day in sorted(days, reverse=True):
            if start and stop < start:
                break
            key = InstanceKey("seeder." + name, day)
            task = reader.engine.tasks.get(key)
            if not task:
                # A manual backfill can omit its Seeder. The earlier handoff still owns it.
                partial_days[str(day)] = days[day]
                continue
            if (
                task.source
                and task.source.task_group_id == name
                and task.spec.task_id == "seeder"
                and reader.permits_task(task)
                and key not in reader.engine.switching
            ):
                target = next(
                    (
                        date.fromisoformat(d)
                        for d, n, closed in task.source.business_offsets
                        if n == 1 and not closed
                    ),
                    None,
                )
                if target and day < target <= stop:
                    times = [t for t in (task.spec.not_before, task.retry_at) if t]
                    plans.append(
                        dict(
                            group=name,
                            template=task.source.task_group_template_id,
                            parameters=dict(task.source.parameters),
                            seeder=key,
                            target=target,
                            stop=stop,
                            expected_at=max(times, default=None),
                            registered=partial_days,
                            blocked=task.phase
                            if task.phase in TERMINAL_STATES or task.phase == TaskState.PAUSED
                            else None,
                            rows=sorted(groups[name]),
                        )
                    )
            partial_days = {}
            stop = date.fromordinal(max(day.toordinal() - 1, 1))
    return sorted(plans, key=lambda p: (p["target"], p["group"]))
