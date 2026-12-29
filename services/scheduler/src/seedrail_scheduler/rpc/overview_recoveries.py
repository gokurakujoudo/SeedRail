"""Report accepted repair batches using frozen relationships and current folder grants."""

from collections import Counter
from hashlib import sha256
from typing import Any

from seedrail_contracts.cascade_requests import CascadeBatch, RecoveryItem
from seedrail_scheduler.domain.execution_records import TaskExecution
from seedrail_scheduler.runtime.cascade_recovery import RecoveryRecord

from .runtime_access import RuntimeAccess


def identify_recovery(source: str, command: CascadeBatch) -> str:
    """Link a receipt to its summary without exposing the operator's request key.

    :param source: Runtime journal identity.
    :param command: Confirmed request with its immutable selection.
    :returns: Opaque identifier scoped to this journal.
    """
    key = (source, command.principal, command.request_id, command.fingerprint)
    return sha256(repr(key).encode()).hexdigest()


def find_attempt(reader: RuntimeAccess, record: RecoveryRecord, index: int) -> TaskExecution:
    """Follow automatic retries without adopting a later independent run.

    :param reader: Runtime for this journal.
    :param record: Accepted recovery with ordered original and replacement executions.
    :param index: Position within the original selection.
    :returns: Last execution belonging to this repair or the original while stopping.
    """
    engine = reader.engine
    if not record.results:
        return engine.executions[record.command.items[index].execution_id]
    eid = record.results[index]
    while eid in engine.retry_successors:
        eid = engine.retry_successors[eid]
    return engine.executions[eid]


def read_recoveries(
    reader: RuntimeAccess, folder: str, expanded: str, offset: int
) -> dict[str, Any]:
    """Page operator actions separately from the business dates those actions affect.

    :param reader: Current principal's authorized observation.
    :param folder: Optional restriction to a registered ancestor.
    :param expanded: Identifier of one visible batch whose graph should be returned.
    :param offset: Skip this many visible summaries, newest first.
    :returns: Scoped totals and up to ten summaries with at most one expanded graph.
    """
    engine = reader.engine
    rows: list[dict[str, Any]] = []
    for record in reversed(engine.cascades.values()):
        command = record.command
        visible: dict[int, tuple[RecoveryItem, TaskExecution, int]] = {}
        for index, item in enumerate(command.items):
            attempt = find_attempt(reader, record, index)
            task = engine.versions[attempt.key][attempt.task_instance_version]
            if reader.permits_task(task, detail=True) and (
                not folder or task.source and folder in task.source.scope
            ):
                priority = engine.priority_overrides.get(attempt.execution_id, task.spec.priority)
                visible[item.execution_id] = (item, attempt, priority)
        if not visible:
            continue
        ticket = identify_recovery(engine.source, command)
        tasks: list[dict[str, Any]] = []
        if expanded == ticket:
            offset = len(rows) // 10 * 10
            for item, attempt, priority in visible.values():
                tasks.append(
                    dict(
                        key=attempt.key,
                        state=attempt.state,
                        version=attempt.task_instance_version,
                        execution_id=attempt.execution_id,
                        execution_number=attempt.attempt,
                        priority=priority,
                        parents=[visible[p][1].key for p in item.parents if p in visible],
                        used=[visible[p][1].key for p in item.used if p in visible],
                    )
                )
        rows.append(
            dict(
                id=ticket,
                at=record.at,
                actor=command.principal,
                status=record.status,
                first=next(iter(visible.values()))[1].key,
                counts=Counter(attempt.state for _, attempt, _ in visible.values()),
                tasks=tasks,
            )
        )
    return dict(total=len(rows), items=rows[offset : offset + 10], offset=offset)
