"""Partition a single authorized grid after applying its shared page and graph limits."""

from datetime import date
from typing import Literal

from seedrail_contracts.task_definitions import InstanceKey

from .grid_scope import GridExpansion, GridScope

type GridPart = Literal["all", "current", "history", "plan"]


def add_forecasts(
    base: GridScope,
    planned: dict[InstanceKey, set[InstanceKey]],
    roots: list[InstanceKey],
    anchor: str,
    steps: list[GridExpansion],
) -> GridScope:
    """Extend a registered graph without displacing a real task at the cell limit.

    :param base: Visible registered tasks after expansion and pagination.
    :param planned: Authorized predictions, indexed by logical identity.
    :param roots: Predictions matching the original date and anchor filters.
    :param anchor: Stable instance ID on a dependency grid.
    :param steps: The operator's expansion clicks in order.
    :returns: A new graph with all real cells reserved before adding candidate edges.
    """
    remaining = base.limit - len(base.chosen)
    scope = GridScope(base.reader, base.roots + roots[:remaining], base.limit)
    scope.chosen.update(base.chosen)
    scope.truncated = base.truncated or len(roots) > remaining
    scope.add_projections(planned)
    if anchor and scope.roots:
        scope.trace_links(steps)
    return scope


def select_cells(
    base: GridScope, scope: GridScope, part: GridPart, center: date | None
) -> set[InstanceKey]:
    """Serialize each registered task once unless a forecast changes its links.

    :param base: Authorized graph before resolving projected tasks.
    :param scope: Same graph with any approved forecasts.
    :param part: Requested part or the complete legacy view.
    :param center: Business date used to open the grid, when supplied.
    :returns: Registered keys for this part. The current part includes running,
        waiting and paused work on every visible date and the selected date.
    """
    registered = scope.chosen - scope.planned.keys()
    if part == "all":
        return registered
    engine = scope.reader.engine
    if part == "plan":
        if scope is base:
            return set()
        # A new Seeder can substantiate creation of an existing task. Resolve the
        # page again only in that case, since the journal links are private.
        if any(engine.tasks[k].spec.task_id == "seeder" for k in registered - base.chosen):
            return registered
        return {
            k
            for k in registered
            if k not in base.chosen
            or base.parents[k] != scope.parents[k]
            or base.children[k] != scope.children[k]
            or base.directions.get(k) != scope.directions.get(k)
            or (k in base.restricted) != (k in scope.restricted)
            or k in scope.planned_children
            or not engine.graph.upstream[k].isdisjoint(scope.planned)
        }
    day = center or max((k.as_of_date for k in base.roots), default=None)
    current = {
        k for k in registered if k.as_of_date == day or engine.tasks[k].active_id is not None
    }
    return current if part == "current" else registered - current
