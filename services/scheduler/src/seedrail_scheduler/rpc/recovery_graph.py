"""Trace registered dependencies and historical dispatch evidence for operators."""

import json
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date
from hashlib import sha256
from typing import Any

from seedrail_contracts.cascade_requests import RecoveryEnvelope
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    DependencyRule,
    InstanceKey,
    TaskDependency,
    TaskState,
)
from seedrail_scheduler.domain.execution_records import TaskInstance
from seedrail_scheduler.store.service_runtime import ServiceRuntime


def count_required(expr: DependencyGroup) -> int:
    """Use the same number of matches for the desk and the Scheduler preview.

    :param expr: Validated dependency group, possibly with a zero threshold.
    :returns: Number of matching children required before the group can release.
    """
    minimum = {DependencyRule.ALL: len(expr.children), DependencyRule.ANY: 1}
    return minimum.get(expr.rule, expr.n or 0)


def needs_origin(expr: TaskDependency | DependencyGroup | None, required: set[InstanceKey]) -> bool:
    """Check whether alternatives could release this task without a selected origin.

    :param expr: Frozen dependency expression.
    :param required: Selected roots and indispensable paths through them.
    :returns: Whether the required count exceeds the number of alternatives.
    """
    if isinstance(expr, TaskDependency):
        return expr.target in required
    if expr is None:
        return False
    independent = sum(not needs_origin(child, required) for child in expr.children)
    return independent < count_required(expr)


def describe_conditions(
    expr: TaskDependency | DependencyGroup | None, visible: dict[InstanceKey, int]
) -> int | dict[str, Any] | None:
    """Encode the minimum matching count without leaking protected upstream keys.

    :param expr: Current registration's scheduling expression.
    :param visible: Authorized keys in this preview and their latest execution IDs.
    :returns: A visible leaf, a count with its alternatives, or an unknown branch.
    """
    if isinstance(expr, TaskDependency):
        return visible.get(expr.target)
    if expr is None:
        return None
    children = [describe_conditions(child, visible) for child in expr.children]
    if None in children:
        return None
    return dict(n=count_required(expr), children=children)


def permits_recovery(task: TaskInstance, folders: set[str]) -> bool:
    """Enforce the folder recorded on this exact version.

    :param task: Registered definition and origin.
    :param folders: Current execution grants.
    :returns: Whether the operator may inspect this version.
    """
    return bool(folders.intersection(task.source.scope if task.source else ("",)))


def trace_edges(
    engine: ServiceRuntime, visible: set[InstanceKey], folders: set[str]
) -> dict[InstanceKey, set[InstanceKey]]:
    """Find historical consumers even after their latest attempt changed sources.

    :param engine: Current journal.
    :param visible: Authorized ordinary task keys.
    :param folders: Grants checked again on historical versions.
    :returns: Parent keys actually used in any accessible dispatch.
    """
    edges: dict[InstanceKey, set[InstanceKey]] = defaultdict(set)
    for key in visible:
        for task in engine.versions[key]:
            if permits_recovery(task, folders):
                for eid in task.attempts:
                    for entry in engine.executions[eid].inputs:
                        if entry.key in visible and permits_recovery(
                            engine.versions[entry.key][entry.task_instance_version or 0], folders
                        ):
                            edges[key].add(entry.key)
    return edges


def describe_action(engine: ServiceRuntime, task: TaskInstance) -> tuple[str, str]:
    """Choose a safe operation before assigning any replacement execution.

    :param engine: Scheduler processing current Worker feedback.
    :param task: Latest activated definition.
    :returns: Suggested action and a reason when a separate operation is needed.
    """
    attempt = engine.executions[task.attempts[-1]]
    if attempt.key in engine.switching or engine.has_pending_key(attempt.key):
        return "blocked", "Another batch owns this task."
    if task.active_id is None:
        return "new", ""
    if attempt.stop_reason:
        return "blocked", "A stop is already pending."
    if task.state == TaskState.RUNNING:
        return "interrupt", ""
    if attempt.dispatch_seq:
        return "blocked", "Reconcile or cancel the existing dispatch first."
    return "reuse", ""


@dataclass
class RecoveryGraph:
    """Hold visible roots, selectable rows and the current snapshot token.

    :param roots: Execution IDs at the start of each selected path.
    :param items: Per-execution facts for this snapshot.
    :param missing: Human-readable boundary notices.
    :param token: Fingerprint of this authorized observation.
    """

    roots: list[int]
    items: dict[int, dict[str, Any]]
    missing: list[str]
    token: str


def inspect_paths(engine: ServiceRuntime, envelope: RecoveryEnvelope) -> RecoveryGraph:
    """Expand one source across the requested dates without synthesizing missing jobs.

    :param engine: Runtime whose facts must still hold at confirmation.
    :param envelope: Verified principal, folder grants and query.
    :returns: Authorized downstream closure and its immediate parents.
    :raises ProtocolError: The anchor is inaccessible or the range has no usable dates.
    """
    query = envelope.request
    key = query.key
    start, end = query.start or key.as_of_date, query.end or key.as_of_date
    until = query.until or date.max
    if not start <= end <= until:
        raise ProtocolError("invalid_range", 422)
    folders = set(envelope.folders)
    visible = {
        k
        for k, task in engine.tasks.items()
        if task.spec.task_id != "seeder"
        and permits_recovery(task, folders)
        and not engine.operations.find_owner(k)
    }
    if key not in visible:
        raise ProtocolError("unavailable_origin", 403)
    origins = {
        k
        for k in visible
        if k.task_instance_id == key.task_instance_id and start <= k.as_of_date <= end
    }
    if not origins:
        raise ProtocolError("no_registered_dates", 422)
    actual = trace_edges(engine, visible, folders)
    consumers: dict[InstanceKey, set[InstanceKey]] = defaultdict(set)
    for child, targets in actual.items():
        for parent in targets:
            consumers[parent].add(child)
    reached = set(origins)
    pending = list(origins)
    notices: set[str] = set()
    while pending:
        parent = pending.pop()
        for child in consumers[parent].union(engine.graph.downstream.get(parent, ())):
            if child not in visible or child.as_of_date > until:
                notices.add("Some successors are outside the selected dates or execution scope.")
            elif child not in reached:
                reached.add(child)
                pending.append(child)
    shown = reached.copy()
    for target in reached:
        parents = actual[target].union(engine.graph.upstream[target])
        if parents - visible:
            notices.add("Some upstream tasks are missing or outside your execution scope.")
        shown.update(parents & visible)

    latest = {k: engine.tasks[k].attempts[-1] for k in shown}
    required = set(origins)
    rows: dict[int, dict[str, Any]] = {}
    for k in engine.graph.order:
        if k not in shown:
            continue
        task = engine.tasks[k]
        attempt = engine.executions[latest[k]]
        action, reason = describe_action(engine, task) if k in reached else ("context", "")
        if k in reached and needs_origin(task.spec.depends, required):
            required.add(k)
        evidence: list[dict[str, Any]] = []
        current: set[int] = set()
        for fact in attempt.inputs:
            if fact.key not in shown or not permits_recovery(
                engine.versions[fact.key][fact.task_instance_version or 0], folders
            ):
                continue
            # A visible node represents the latest attempt. Dispatch used a specific
            # execution and correction, even when the parent was later withdrawn.
            parent_id = latest[fact.key]
            assert fact.execution_id is not None
            evidence.append(
                dict(
                    **asdict(fact),
                    parent_id=parent_id,
                    execution_number=engine.executions[fact.execution_id].attempt,
                )
            )
            if (
                fact.execution_id == parent_id
                and fact.correction_count == engine.tasks[fact.key].correction_count
            ):
                current.add(parent_id)
        rows[latest[k]] = dict(
            id=latest[k],
            key=dict(task_instance_id=k.task_instance_id, as_of_date=k.as_of_date),
            version=task.task_instance_version,
            state=task.state,
            action=action,
            reason=reason,
            execution_number=attempt.attempt,
            priority=engine.priority_overrides.get(latest[k], task.spec.priority)
            if action == "reuse"
            else task.spec.priority,
            # Only a retained wait keeps the deadline of the prior recovery.
            deadline=task.spec.deadline
            if action in ("new", "interrupt")
            else attempt.deadline_override or task.spec.deadline,
            revision=task.manual_revision,
            required=k in required,
            conditions=describe_conditions(task.spec.depends, latest),
            current_actual=sorted(current),
            inputs=evidence,
            bypassed=bool(attempt.manual_action),
            parents=sorted(latest[p] for p in (actual[k] | engine.graph.upstream[k]) & shown),
            actual=sorted(latest[p] for p in actual[k] & shown),
            dispatch_seq=attempt.dispatch_seq,
            worker=attempt.worker,
        )
    roots = sorted(latest[k] for k in origins)
    material = [
        engine.source,
        envelope.principal,
        query.key.task_instance_id,
        start,
        end,
        until,
        roots,
        rows,
        sorted(notices),
    ]
    token = sha256(json.dumps(material, default=str, sort_keys=True).encode()).hexdigest()
    return RecoveryGraph(roots, rows, sorted(notices), token)
