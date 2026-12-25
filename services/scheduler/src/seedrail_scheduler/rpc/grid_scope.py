"""Select a date-bounded dependency graph and replay explicit edge expansions."""

from collections import defaultdict, deque
from collections.abc import Iterator
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter
from seedrail_contracts.rpc_messages import WireRecord
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.task_definitions import InstanceKey

from .runtime_access import RuntimeAccess

type GridDirection = Literal["upstream", "downstream"]
DIRECTIONS: tuple[GridDirection, ...] = ("upstream", "downstream")


class GridExpansion(WireRecord):
    """Request the next adjacent links from an already visible task.

    :param key: Exact rendered task ID and business date.
    :param direction: Side of the task to expand.
    """

    key: InstanceKey
    direction: GridDirection


GRID_STEPS = TypeAdapter(Annotated[list[GridExpansion], Field(max_length=4000)])


def parse_expansions(raw: str) -> list[GridExpansion]:
    """Decode the ordered clicks for one stateless request.

    :param raw: A JSON array of task keys and directions.
    :returns: Up to two directional clicks per maximum grid cell.
    :raises ProtocolError: The request has malformed keys or exceeds the replay budget.
    """
    try:
        return GRID_STEPS.validate_json(raw, strict=True, extra="forbid")
    except ValueError as error:
        raise ProtocolError("invalid_range", 422) from error


class GridScope:
    """Track the exact links reached from the selected business dates."""

    def __init__(self, reader: RuntimeAccess, seeds: list[InstanceKey], limit: int) -> None:
        """Reserve the budget for authorized roots before finding their neighbors.

        :param reader: Current observation and verified folder grants.
        :param seeds: Authorized roots in descending date order.
        :param limit: Maximum number of distinct cells.
        :returns: None.
        """
        self.reader = reader
        self.limit = limit
        self.roots = seeds[:limit]
        self.chosen = set(self.roots)
        self.directions: dict[InstanceKey, set[GridDirection]] = {
            key: set(DIRECTIONS) for key in self.roots
        }
        self.truncated = len(seeds) > limit
        self.masked: set[InstanceKey] = set()
        self.restricted: set[InstanceKey] = set()
        self.parents: dict[InstanceKey, set[InstanceKey]] = defaultdict(set)
        self.children: dict[InstanceKey, set[InstanceKey]] = defaultdict(set)
        self.prior_parents: dict[InstanceKey, set[InstanceKey]] = defaultdict(set)
        self.prior_children: dict[InstanceKey, set[InstanceKey]] = defaultdict(set)
        self.planned: dict[InstanceKey, set[InstanceKey]] = {}

    def add_projections(self, projected: dict[InstanceKey, set[InstanceKey]]) -> None:
        """Index only prospective keys that have not been registered yet.

        :param projected: Authorized forecast keys and dependency targets.
        :returns: None. Candidate links never enter the dispatch graph.
        """
        self.planned = projected
        for child, parents in projected.items():
            for parent in parents:
                self.prior_children[parent].add(child)

    def find_neighbors(self, key: InstanceKey, direction: GridDirection) -> Iterator[InstanceKey]:
        """Join current definitions to visible dispatches from superseded versions.

        :param key: Authorized source cell.
        :param direction: Which adjacency list to inspect.
        :yields: Registered neighbors, excluding private commands outside this desk.
        """
        graph = self.reader.engine.graph
        if direction == "upstream":
            neighbors = self.prior_parents.get(key, set()).union(
                self.planned[key] if key in self.planned else graph.upstream[key]
            )
        else:
            neighbors = self.prior_children.get(key, set()).union(graph.downstream.get(key, ()))
        for target in sorted(neighbors):
            if target in self.planned:
                yield target
                continue
            if target not in graph.tasks:
                self.restricted.add(key)
                continue
            if self.reader.is_temporary_task(target) and not self.reader.permits_key(target):
                continue
            yield target

    def add_neighbors(self, key: InstanceKey, direction: GridDirection) -> list[InstanceKey]:
        """Record each direct edge, including missing edges between existing cells.

        :param key: Authorized expansion source.
        :param direction: Direction of this step.
        :returns: Added or previously visible neighbors that can themselves be explored.
        """
        visible: list[InstanceKey] = []
        for target in self.find_neighbors(key, direction):
            if len(self.chosen) >= self.limit and target not in self.chosen:
                self.truncated = True
                continue
            self.chosen.add(target)
            parent, child = (target, key) if direction == "upstream" else (key, target)
            self.parents[child].add(parent)
            self.children[parent].add(child)
            if target in self.planned or self.reader.permits_key(target):
                self.directions.setdefault(target, set()).add(direction)
                visible.append(target)
            else:
                self.masked.add(target)
                self.restricted.add(key)
        return visible

    def trace_links(self, steps: list[GridExpansion]) -> None:
        """Follow same-day chains, then apply each visible click by one hop.

        :param steps: Ordered clicks reused when refreshing the current observation.
        :returns: None. Cross-date links end automatic traversal. An inaccessible
            or unreachable click cannot start an independent search.
        """
        for direction in DIRECTIONS:
            queue = deque(self.roots)
            seen = set(self.roots)
            while queue:
                key = queue.popleft()
                for target in self.add_neighbors(key, direction):
                    if target.as_of_date == key.as_of_date and target not in seen:
                        seen.add(target)
                        queue.append(target)
        applied: set[GridExpansion] = set()
        for step in steps:
            if step.direction in self.directions.get(step.key, set()) and step not in applied:
                applied.add(step)
                self.add_neighbors(step.key, step.direction)

    def list_expansions(self, key: InstanceKey) -> list[GridDirection]:
        """Offer only directions that still contain missing links.

        :param key: Authorized cell in a dependency view.
        :returns: Sides with a direct connection omitted from the current selection.
        """
        choices: list[GridDirection] = []
        for direction in DIRECTIONS:
            if direction not in self.directions[key]:
                continue
            shown = self.parents[key] if direction == "upstream" else self.children[key]
            if any(target not in shown for target in self.find_neighbors(key, direction)):
                choices.append(direction)
        return choices
