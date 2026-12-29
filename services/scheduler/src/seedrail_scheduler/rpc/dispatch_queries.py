"""Serve condition pages and historical graphs scoped to the observed database."""

from typing import Literal

from fastapi import Query
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_scheduler.domain.dispatch_observations import observe_candidates

from .dispatch_graph import DispatchGraph
from .runtime_access import RuntimeAccess
from .runtime_views import RuntimeViews


class DispatchQueries:
    """Read evidence without executing commands or advancing the scheduler."""

    def __init__(self, view: RuntimeViews) -> None:
        """Keep queries on the existing scheduler observation boundary.

        :param view: Server-side runtime views.
        :returns: None.
        """
        self.view = view

    async def read_dispatch(
        self,
        eid: int,
        source: str,
        access: str,
        mode: Literal["dispatch", "current"] = "dispatch",
        offset: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=200),
        cells: int = Query(600, ge=1, le=2000),
    ) -> dict[str, object]:
        """Distinguish the first dispatch from a hypothetical check of today's latest attempt.

        :param eid: Global execution identifier.
        :param source: Expected runtime identity.
        :param access: Verified Management folder grants.
        :param mode: Original dispatch or fresh evaluation of the current definition.
        :param offset: First condition in pre-order.
        :param limit: Number of condition rows to return.
        :param cells: Maximum visible graph nodes.
        :returns: Time-stamped, permission-filtered graph and condition page.
        :raises ProtocolError: Wrong source, hidden attempt or stale current request.
        :raises sqlite3.Error: The temporary ownership index could not be read.
        """
        engine = self.view.engine
        if source != engine.source:
            raise ProtocolError("source_changed", 409)
        reader = RuntimeAccess(self.view, access)
        attempt = engine.executions.get(eid)
        if not attempt or not reader.permits_task(
            engine.versions[attempt.key][attempt.task_instance_version], True
        ):
            raise ProtocolError("unknown_execution", 404)
        task = engine.tasks[attempt.key]
        latest = task.attempts[-1] if reader.permits_task(task, True) else None
        graph = DispatchGraph(reader, attempt, cells)
        history = engine.overview.history
        record = history.dispatches.get(eid)
        if mode == "current":
            if eid != latest:
                raise ProtocolError("execution_changed", 409)
            graph.visit_inputs(
                attempt, observe_candidates(task, engine.tasks, engine.switching), False
            )
        else:
            graph.trace_ancestors()
            graph.trace_consumers()
        frozen = record if mode == "dispatch" else None
        rows = [] if graph.conditions_restricted else graph.conditions
        result = self.view.stamp_view(
            key=attempt.key,
            version=attempt.task_instance_version,
            execution_id=eid,
            execution_number=attempt.attempt,
            latest_id=latest,
            dispatched_at=frozen.at if frozen else None,
            frame=frozen.frame if frozen else None,
            dispatched=bool(attempt.dispatch_seq),
            bypassed=bool(frozen and attempt.manual_action),
            restricted=graph.restricted,
            conditions_restricted=graph.conditions_restricted,
            truncated=graph.truncated,
            items=graph.export_nodes(),
            total=len(rows),
            conditions=rows[offset : offset + limit],
        )
        return result
