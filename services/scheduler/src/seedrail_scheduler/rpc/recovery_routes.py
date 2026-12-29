"""Validate and submit an idempotent recovery through the Scheduler writer."""

import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256

from fastapi import Request
from seedrail_contracts.cascade_requests import (
    CascadeBatch,
    CascadeRequest,
    RecoveryEnvelope,
    RecoveryItem,
)
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.task_definitions import CLOSED_STATES, TaskState
from seedrail_scheduler.runtime.cascade_recovery import RecoveryRecord
from seedrail_scheduler.store.service_runtime import ServiceRuntime

from .overview_recoveries import identify_recovery
from .recovery_graph import RecoveryGraph, inspect_paths, permits_recovery


def build_selection(
    command: CascadeRequest, graph: RecoveryGraph, at: datetime
) -> tuple[RecoveryItem, ...]:
    """Check connected paths and extend only finite earlier deadlines.

    :param command: Operator selections for the displayed graph.
    :param graph: Recomputed server-side graph.
    :param at: Current Scheduler time.
    :returns: Frozen execution choices in submission order.
    :raises ProtocolError: Stale or ambiguous selection or an expired start window.
    """
    if command.token != graph.token:
        raise ProtocolError("stale_recovery")
    if command.minutes and command.target:
        raise ProtocolError("ambiguous_deadline", 422)
    keys = {x.id for x in command.items}
    if not keys or len(keys) != len(command.items) or not keys <= graph.items.keys():
        raise ProtocolError("invalid_selection", 422)
    linked = keys.intersection(graph.roots)
    remaining = keys - linked
    while remaining:
        found = {k for k in remaining if linked.intersection(graph.items[k]["parents"])}
        if not found:
            raise ProtocolError("unselected_parent", 422)
        linked.update(found)
        remaining.difference_update(found)
    rows: list[RecoveryItem] = []
    for choice in command.items:
        row = graph.items[choice.id]
        if row["action"] in ("blocked", "context"):
            raise ProtocolError("unavailable_selection")
        deadline: datetime | None = row["deadline"]
        if choice.extend and deadline:
            try:
                if command.target:
                    deadline = max(deadline, command.target.astimezone(UTC))
                elif command.minutes:
                    deadline += timedelta(minutes=command.minutes)
                else:
                    raise ProtocolError("missing_deadline", 422)
            except OverflowError as exc:
                raise ProtocolError("invalid_deadline", 422) from exc
        if row["action"] == "reuse" and row["bypassed"] and not choice.paused:
            deadline = None
        if deadline and deadline < at and not choice.paused:
            raise ProtocolError("deadline_passed")
        rows.append(
            RecoveryItem(
                choice.id,
                row["state"],
                choice.paused,
                deadline,
                command.priority,
                tuple(i for i in row["parents"] if i in keys),
                tuple(i for i in row.get("actual", ()) if i in keys),
            )
        )
    return tuple(rows)


def read_record(
    engine: ServiceRuntime, record: RecoveryRecord, folders: set[str], *, require_all: bool = False
) -> dict[str, object]:
    """Resolve only the actual old or new execution, without switching to a later attempt.

    :param engine: Original runtime.
    :param record: Persistent selection and confirmation.
    :param folders: Current execution grants.
    :param require_all: Require current execution rights on every item for a repeated submission.
    :returns: Authorized rows, or an empty mapping if the entire request is hidden.
    :raises ProtocolError: An operator resubmitted after losing access to a selected item.
    """
    rows: list[dict[str, object]] = []
    for index, item in enumerate(record.command.items):
        eid = record.results[index] if record.results else None
        attempt = engine.executions[eid or item.execution_id]
        task = engine.versions[attempt.key][attempt.task_instance_version]
        if not permits_recovery(task, folders):
            if require_all:
                raise ProtocolError("unavailable_selection", 403)
            continue
        rows.append(
            dict(
                id=item.execution_id,
                key=attempt.key,
                state=attempt.state,
                version=attempt.task_instance_version,
                execution_id=eid,
                execution_number=attempt.attempt if eid else None,
                choice="interrupt"
                if item.state == TaskState.RUNNING
                else "new"
                if item.state in CLOSED_STATES
                else "reuse",
                before=item.state,
                deadline=item.deadline,
                paused=item.paused,
                priority=item.priority,
            )
        )
    return (
        dict(
            source=engine.source,
            request_id=record.command.request_id,
            recovery=identify_recovery(engine.source, record.command),
            at=record.at,
            items=rows,
            status=record.status,
        )
        if rows
        else {}
    )


class RecoveryRoutes:
    """Expose the private recovery journal to authenticated Management calls."""

    def __init__(self, engine: ServiceRuntime) -> None:
        """Attach to the single writer.

        :param engine: Runtime shared with normal task dispatch.
        :returns: None.
        """
        self.engine = engine

    async def list_cascades(self, principal: str, folders: str) -> dict[str, object]:
        """List only visible rows belonging to the authenticated operator.

        :param principal: Verified identity.
        :param folders: Serialized task execution grants.
        :returns: Recovery receipts with their actual execution progress.
        """
        allowed = set[str](json.loads(folders))
        return dict(
            items=[
                row
                for (actor, _), record in reversed(self.engine.cascades.items())
                if actor == principal and (row := read_record(self.engine, record, allowed))
            ]
        )

    async def submit_cascade(self, request: Request) -> dict[str, object]:
        """Preview or commit one authorized graph without yielding during admission.

        :param request: Authenticated Management message.
        :returns: Preview rows or one persistent idempotent receipt.
        :raises ProtocolError: The scope, target or snapshot changed.
        :raises ValueError: The request is malformed.
        """
        envelope = RecoveryEnvelope.model_validate_json(await request.body(), strict=True)
        query = envelope.request
        engine = self.engine
        if not envelope.confirm:
            graph = inspect_paths(engine, envelope)
            return dict(
                source=engine.source,
                roots=graph.roots,
                items=list(graph.items.values()),
                missing=graph.missing,
                token=graph.token,
            )
        rid = query.request_id
        if not rid:
            raise ProtocolError("missing_request_id", 422)
        identity = envelope.principal, rid
        payload = query.model_dump_json(exclude={"priority"} if query.priority is None else set())
        signature = sha256(payload.encode()).hexdigest()
        if existing := engine.cascades.get(identity):
            if existing.command.fingerprint != signature:
                raise ProtocolError("request_conflict")
        else:
            at = datetime.now(UTC)
            engine.advance_before(at)
            selection = build_selection(query, inspect_paths(engine, envelope), at)
            engine.commit_inputs(at, CascadeBatch(*identity, signature, selection))
        return read_record(
            engine, engine.cascades[identity], set(envelope.folders), require_all=True
        )
