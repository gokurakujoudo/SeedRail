"""Build bounded business-day grids from committed Scheduler facts."""

from collections import Counter, deque
from collections.abc import Iterator
from datetime import date
from typing import Any

from seedrail_contracts.grid_projections import GridProjection
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.task_definitions import InstanceKey
from seedrail_scheduler.domain.execution_records import DependencyEvidence, TaskInstance

from .grid_origins import read_origins, read_registrations
from .grid_parts import GridPart, add_forecasts, select_cells
from .grid_scope import GridScope, parse_expansions
from .grid_status import read_cell_status
from .grid_window import center_window, find_handoffs
from .runtime_access import RuntimeAccess
from .runtime_views import RuntimeViews


class GridQueries(RuntimeViews):
    """Expose a shared observation for static and anchored task grids."""

    def iterate_inputs(
        self,
        scope: GridScope,
        versions: list[TaskInstance],
        detail: bool = False,
    ) -> Iterator[tuple[int | None, DependencyEvidence]]:
        """Show only the dispatch evidence of the execution that owns the cell.

        :param scope: Access checks and displayed boundaries for this observation.
        :param versions: Selected versions of one visible logical task.
        :param detail: Whether the caller can inspect the current task's executions.
        :yields: The consumer execution ID and its upstream fact. A missing ID
            permits a link only, without execution details.
        """
        reader = scope.reader
        task = versions[-1]
        key = task.spec.key
        eid = task.attempts[-1]
        for fact in self.engine.executions[eid].inputs:
            if reader.permits_key(fact.key) and reader.permits_key(
                fact.key, fact.task_instance_version
            ):
                yield eid if detail else None, fact
            elif (
                fact.key in scope.masked
                and fact.task_instance_version == self.engine.tasks[fact.key].task_instance_version
            ):
                yield None, fact
            else:
                scope.restricted.add(key)

    def read_cell(self, scope: GridScope, key: InstanceKey, dynamic: bool) -> dict[str, Any]:
        """Project the selected links and the permitted fields of one task.

        :param scope: Cells and edges reached in this observation.
        :param key: Selected logical instance.
        :param dynamic: Whether to restrict links to the actual graph traversal.
        :returns: Cell data or a boundary with only the identity, state and visible links.
        """
        reader = scope.reader
        task = self.engine.tasks[key]
        spec = task.spec
        source = task.source
        incoming = self.engine.graph.upstream[key]
        if dynamic:
            candidates = incoming.intersection(scope.parents[key])
        else:
            candidates = frozenset(
                p for p in incoming if p in scope.planned or reader.permits_key(p)
            )
            if len(candidates) != len(incoming):
                scope.restricted.add(key)
        used: set[InstanceKey] = set()
        facts: deque[dict[str, Any]] = deque(maxlen=51)
        detail = key not in scope.masked and reader.permits_task(task, True)
        versions = self.engine.versions[key]
        for eid, fact in self.iterate_inputs(scope, versions, detail):
            if dynamic and fact.key not in scope.parents[key]:
                continue
            used.add(fact.key)
            if eid is not None:
                facts.append(
                    dict(
                        run=eid,
                        execution_number=self.engine.executions[eid].attempt,
                        input=self.describe_input(fact),
                    )
                )
        cell: dict[str, Any] = dict(
            key=key,
            state=task.state,
            parents=sorted(candidates | used),
            candidate_parents=sorted(candidates),
            evidence_parents=sorted(used),
            expandable=[],
        )
        if key in scope.masked:
            return dict(cell, masked=True)
        local = spec.not_before.astimezone() if spec.not_before else None
        offset = None
        holiday = False
        if local and source:
            for day, count, closed in source.business_offsets:
                if day == str(local.date()):
                    offset, holiday = count, closed
                    break
        return dict(
            cell,
            group=source.task_group_id if source else None,
            task_id=spec.task_id,
            version=task.task_instance_version,
            attempts=len(task.attempts) if detail else None,
            not_before=spec.not_before,
            offset=offset,
            holiday=holiday,
            restricted=key in scope.restricted,
            inputs=list(facts)[-50:],
            more=len(facts) > 50,
            switching=key in self.engine.switching,
            expandable=scope.list_expansions(key) if dynamic else [],
            **read_cell_status(reader, versions),
        )

    async def read_grid(
        self,
        access: str,
        group: str = "",
        anchor: str = "",
        start: date | None = None,
        end: date | None = None,
        expand: str = "[]",
        limit: int = 600,
        center: date | None = None,
        center_id: str = "",
        projection: GridProjection | None = None,
        before: date | None = None,
        before_id: str = "",
        part: GridPart = "all",
    ) -> dict[str, object]:
        """Trace current dependencies and recorded dispatches in one observation.

        :param access: Verified read roots.
        :param group: Rendered group ID for a static grid.
        :param anchor: Stable instance ID for a dependency grid.
        :param start: First anchor business day.
        :param end: Last anchor business day.
        :param expand: Ordered JSON array of directional clicks for a dependency view.
        :param limit: Budget for visible cells.
        :param center: Optional business date chosen from a task instance.
        :param center_id: Task whose frozen calendar supplies the default limits.
        :param projection: Internal second read with authorized projected candidates.
        :param before: Business day of the last registered cell on the previous group page.
        :param before_id: Tie breaker within that business day, exclusive.
        :param part: Current tasks, history and receipts, forecast changes or the entire grid.
        :returns: Each cell's visible parents, the current and recorded subsets,
            and up to 50 authorized input facts from the same revision.
        :raises ProtocolError: The selection is ambiguous or outside the supported limits.
        """
        steps = parse_expansions(expand)
        if (
            bool(group) == bool(anchor)
            or bool(center) != bool(center_id)
            or not 1 <= limit <= 2000
            or (group and steps)
            or bool(before) != bool(before_id)
            or (anchor and before)
            or (start and end and start > end)
        ):
            raise ProtocolError("invalid_range", 422)
        reader = RuntimeAccess(self, access)
        reader.load_owners()
        if center and not start and not end:
            start, end = center_window(reader, center, center_id, group, anchor)
        tasks = self.engine.tasks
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
        counts = Counter(tasks[key].state for key in seeds)
        if before:
            seeds = [k for k in seeds if (k.as_of_date, k.task_instance_id) < (before, before_id)]
        next_page = None
        if group and len(seeds) > limit:
            cursor = seeds[limit - 1]
            next_page = dict(day=cursor.as_of_date, task=cursor.task_instance_id)
        base = GridScope(reader, seeds, limit)
        if anchor and base.roots:
            base.trace_links(steps)
        scope = base
        planned: dict[InstanceKey, set[InstanceKey]] = {}
        if projection:
            if (
                projection.source != self.engine.source
                or projection.revision != self.engine.read_revision()
            ):
                raise ProtocolError("grid_changed")
            planned = {
                row.key: set(row.parents) for row in projection.candidates if row.key not in tasks
            }
            roots = [
                k
                for k in planned
                if (not anchor or k.task_instance_id == anchor)
                and (not start or k.as_of_date >= start)
                and (not end or k.as_of_date <= end)
            ]
            scope = add_forecasts(base, planned, roots, anchor, steps)
        selected = select_cells(base, scope, part, center)
        cells = [self.read_cell(scope, key, bool(anchor)) for key in sorted(selected)]
        forecasts = [
            dict(
                key=key,
                parents=sorted(
                    scope.parents[key] if anchor else parents.intersection(scope.chosen)
                ),
                restricted=key in scope.restricted or (not anchor and bool(parents - scope.chosen)),
                expandable=scope.list_expansions(key) if anchor else [],
            )
            for key, parents in planned.items()
            if key in scope.chosen
        ]
        return self.stamp_view(
            items=cells,
            _origins=read_origins(scope, selected) if selected else {},
            _registrations=read_registrations(scope, group, start, end)
            if part in ("all", "history")
            else {},
            registered_total=counts.total() if group else len(scope.chosen) - len(forecasts),
            registered_counts=dict(counts) if group else {},
            next_page=next_page,
            _predictions=forecasts,
            truncated=scope.truncated,
            total=len(cells),
            range_start=start,
            range_end=end,
            handoffs=find_handoffs(scope, group, anchor, start, end)
            if part in ("all", "plan")
            and end
            and not projection
            and not scope.truncated
            and not before
            else [],
        )
