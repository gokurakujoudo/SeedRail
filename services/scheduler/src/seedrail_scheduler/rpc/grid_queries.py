"""Build bounded business-day grids from committed Scheduler facts."""

from collections import defaultdict, deque
from datetime import date
from typing import Any

from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.task_definitions import InstanceKey

from .runtime_access import RuntimeAccess
from .runtime_views import RuntimeViews


class GridQueries(RuntimeViews):
    """Expose a shared observation for static and anchored task grids."""

    async def read_grid(
        self,
        access: str,
        group: str = "",
        anchor: str = "",
        start: date | None = None,
        end: date | None = None,
        depth: int = 4,
        limit: int = 600,
        evidence: bool = False,
    ) -> dict[str, object]:
        """Follow upstream and downstream separately, keeping every original date.

        :param access: Verified read roots.
        :param group: Rendered group ID for a static grid.
        :param anchor: Stable instance ID for a dependency grid.
        :param start: First anchor business day.
        :param end: Last anchor business day.
        :param depth: Maximum number of edges in each direction.
        :param limit: Budget for visible cells.
        :param evidence: Use frozen dispatch records instead of candidate edges.
        :returns: Authorized cells and edges from one revision.
        :raises ProtocolError: The selection is ambiguous or outside the supported limits.
        """
        if (
            bool(group) == bool(anchor)
            or not 1 <= limit <= 2000
            or not 0 <= depth <= 24
            or (start and end and start > end)
        ):
            raise ProtocolError("invalid_range", 422)
        reader = RuntimeAccess(self, access)
        tasks = self.engine.tasks
        graph = self.engine.graph
        seeds = sorted(
            (
                k
                for k, t in tasks.items()
                if (
                    k.task_instance_id == anchor
                    if anchor
                    else t.source and t.source.task_group_id == group
                )
                and (not start or k.as_of_date >= start)
                and (not end or k.as_of_date <= end)
                and reader.permits_task(t)
            ),
            key=lambda k: (k.as_of_date, k.task_instance_id),
            reverse=True,
        )
        parents: dict[InstanceKey, set[InstanceKey]] = defaultdict(set)
        children: dict[InstanceKey, set[InstanceKey]] = defaultdict(set)
        restricted: set[InstanceKey] = set()
        facts: dict[InstanceKey, list[dict[str, Any]]] = defaultdict(list)
        if evidence:
            for execution in self.engine.executions.values():
                key = execution.key
                if (
                    not execution.inputs
                    or not reader.permits_key(key)
                    or not reader.permits_key(key, execution.task_instance_version)
                ):
                    continue
                for fact in execution.inputs:
                    if not reader.permits_key(
                        fact.key, fact.task_instance_version
                    ) or not reader.permits_key(fact.key):
                        restricted.add(key)
                        continue
                    parents[key].add(fact.key)
                    children[fact.key].add(key)
                    if reader.permits_task(tasks[key], True):
                        facts[key].append(dict(run=execution.execution_id, input=fact))
        truncated = len(seeds) > limit
        chosen = set(seeds[:limit])
        if anchor:
            for direction in (
                (parents, children) if evidence else (graph.upstream, graph.downstream)
            ):
                queue = deque((key, 0) for key in seeds[:limit])
                seen = set(seeds[:limit])
                while queue:
                    key, level = queue.popleft()
                    for target in sorted(direction.get(key, ())):
                        if target in seen:
                            continue
                        if not reader.permits_key(target):
                            restricted.add(key)
                            continue
                        if target not in tasks:
                            continue
                        if level >= depth or (len(chosen) >= limit and target not in chosen):
                            truncated = True
                            continue
                        chosen.add(target)
                        seen.add(target)
                        queue.append((target, level + 1))
        cells: list[dict[str, Any]] = []
        for key in sorted(chosen):
            task = tasks[key]
            spec = task.spec
            source = task.source
            incoming = parents[key] if evidence else graph.upstream[key]
            shown = [p for p in sorted(incoming) if reader.permits_key(p)]
            local = spec.not_before.astimezone() if spec.not_before else None
            offset = None
            holiday = False
            if local and source:
                for day, count, closed in source.business_offsets:
                    if day == str(local.date()):
                        offset, holiday = count, closed
                        break
            cells.append(
                dict(
                    key=key,
                    group=source.task_group_id if source else None,
                    version=task.task_instance_version,
                    state=task.state,
                    attempts=len(task.attempts) if reader.permits_task(task, True) else None,
                    not_before=spec.not_before,
                    offset=offset,
                    holiday=holiday,
                    parents=shown,
                    restricted=key in restricted or len(shown) != len(incoming),
                    inputs=facts[key][-50:],
                    more=len(facts[key]) > 50,
                    switching=key in self.engine.switching,
                )
            )
        return self.stamp_view(items=cells, truncated=truncated, total=len(cells))
