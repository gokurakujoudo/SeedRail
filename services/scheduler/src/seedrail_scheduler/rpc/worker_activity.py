"""Expose current and archived dispatches after per-version authorization."""

from typing import Any

from seedrail_contracts.rpc_transport import ProtocolError

from .runtime_access import RuntimeAccess
from .runtime_views import RuntimeViews


def read_activity(
    view: RuntimeViews, reader: RuntimeAccess, name: str, offset: int
) -> dict[str, object]:
    """Filter rows before creating node totals, history pages and stop targets.

    :param view: Scheduler observation without a network yield.
    :param reader: Version-aware access filter.
    :param name: Optional selected Worker.
    :param offset: First visible historical row to return.
    :returns: Node summaries and a page of exact visible dispatches.
    :raises ProtocolError: The requested node is unknown or hidden.
    :raises sqlite3.Error: The assignment journal cannot be read.
    """
    global_view = "" in reader.grants["task_view"]
    visible: set[str] = set(view.names) if global_view else set()
    current: list[dict[str, Any]] = []
    history: list[dict[str, Any]] = []
    engine = view.engine
    total = 0
    if name or not global_view:
        for eid, seq, worker, dispatched_at in engine.operations.db.execute(
            "SELECT eid,seq,worker,dispatched_at FROM assignments ORDER BY rowid DESC"
        ):
            attempt = engine.executions[eid]
            version = attempt.task_instance_version
            task = engine.versions[attempt.key][version]
            if not reader.permits_task(task):
                continue
            visible.add(worker)
            if worker != name:
                continue
            reassigned = attempt.dispatch_seq != seq
            moved = reassigned or worker != attempt.worker
            live = not moved and attempt.outcome is None
            if not live:
                total += 1
                if total <= offset or total > offset + 50:
                    continue
            detail = reader.permits_task(task, True)
            stopping = bool(attempt.stop_reason or attempt.key in engine.switching)
            (current if live else history).append(
                dict(
                    key=attempt.key,
                    execution_id=eid if detail else None,
                    execution_number=attempt.attempt if detail else None,
                    version=version,
                    dispatch_seq=seq if detail else None,
                    state=("reassigned" if reassigned else "unaccepted")
                    if moved
                    else attempt.state,
                    stopping=stopping and live,
                    dispatched_at=dispatched_at if detail else None,
                    started_at=None if moved or not detail else attempt.started_at,
                    finished_at=None if moved or not detail else attempt.finished_at,
                    can_open=detail and reader.permits_key(attempt.key),
                    can_stop=live and not stopping and reader.permits_task(task, write=True),
                )
            )
    if name and name not in visible:
        raise ProtocolError("unknown_worker", 404)
    nodes: list[dict[str, Any]] = []
    for worker in sorted(visible):
        row = view.read_worker(worker)
        if not global_view:
            row = dict(name=worker, connected=row["connected"], heartbeat=row["heartbeat"])
        nodes.append(row)
    return view.stamp_view(
        items=nodes, current=current, history=history, total=total, limited=not global_view
    )
