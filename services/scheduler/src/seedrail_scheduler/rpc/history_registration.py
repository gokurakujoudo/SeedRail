"""Check a frozen selection against live reservations and admit every day together."""

import json
from dataclasses import replace
from datetime import UTC, date, datetime
from hashlib import sha256
from typing import Any

from seedrail_contracts.dependency_order import iterate_targets
from seedrail_contracts.historical_seeds import HistoricalRequest, HistoricalWindow
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.seed_batches import SeedBatch, encode_batch
from seedrail_contracts.task_definitions import TaskSpec
from seedrail_contracts.worker_dispatch import DispatchRequest
from seedrail_scheduler.domain.execution_records import TaskInstance
from seedrail_scheduler.runtime.seed_decisions import decide_revision
from seedrail_scheduler.runtime.version_switch import requires_worker_stop

from .runtime_access import RuntimeAccess
from .runtime_views import RuntimeViews


def exclude_credential(spec: TaskSpec) -> TaskSpec:
    """Compare business inputs independently of one reissued continuation grant.

    :param spec: Existing or proposed definition.
    :returns: The original task or a copy without the internal Seeder credential.
    :raises ValueError: A copied command fails definition validation.
    """
    if spec.task_id != "seeder":
        return spec
    return replace(spec, env=tuple((k, v) for k, v in spec.env if k != "SEEDRAIL_CONTINUATION"))


def describe_definition(
    reader: RuntimeAccess, spec: TaskSpec, batch: SeedBatch | None
) -> dict[str, Any]:
    """Expose comparable fields without grants, internal commands or hidden dependencies.

    :param reader: Access filter for referenced tasks.
    :param spec: Existing or proposed version.
    :param batch: Registration metadata for that version.
    :returns: Safe definition for the business comparison.
    """
    hidden = any(not reader.permits_key(key) for key in iterate_targets(spec.depends))
    return dict(
        task_id=spec.task_id,
        group=batch.task_group_id if batch else None,
        template=batch.task_group_template_id if batch else None,
        parameters=dict(batch.parameters) if batch else {},
        argv=spec.argv if spec.task_id != "seeder" else None,
        depends=None if hidden else spec.depends,
        restricted=hidden,
        tags=sorted(spec.tags),
        initial_state=spec.initial_state,
        skip_when=spec.skip_when,
        priority=spec.priority,
        retries=spec.retries,
        retry_delay=spec.retry_delay,
        timeout=spec.timeout,
        deadline=spec.deadline,
        not_before=spec.not_before,
        expected_exit_codes=spec.expected_exit_codes,
    )


def build_comparison(
    reader: RuntimeAccess,
    consumers: RuntimeAccess,
    batch: SeedBatch,
    spec: TaskSpec,
    old: TaskInstance | None,
) -> dict[str, Any]:
    """Describe a candidate and the active attempt it would interrupt.

    :param reader: Scheduler access filter.
    :param consumers: Visibility filter used only for the list of direct consumer names.
    :param batch: Daily origin.
    :param spec: One candidate task.
    :param old: Current definition if registered.
    :returns: Comparison and an opaque selection key.
    :raises ProtocolError: Registration is reserved or out of scope.
    :raises ValueError: The command cannot be delivered.
    """
    engine = reader.engine
    key = spec.key
    if (
        reader.is_temporary_task(key)
        or old
        and (
            not reader.permits_task(old, write=True)
            or (old.spec.task_id == "seeder") != (spec.task_id == "seeder")
        )
    ):
        raise ProtocolError("folder_conflict", 403)
    if engine.has_pending_key(key):
        raise ProtocolError("version_pending")
    DispatchRequest(
        source=engine.source,
        execution_id=1,
        key=key,
        version=0,
        attempt=1,
        worker="validation",
        argv=spec.argv,
        env=spec.env,
        cwd=spec.cwd,
    )
    version = old.task_instance_version if old else None
    active = engine.executions[old.active_id] if old and old.active_id else None
    latest = engine.executions[old.attempts[-1]] if old else None
    decision, reason = decide_revision(batch, spec, engine.versions.get(key, []), engine.executions)
    before = describe_definition(reader, old.spec, old.source) if old else None
    after = describe_definition(reader, spec, batch)
    return dict(
        day=str(key.as_of_date),
        task=key.task_instance_id,
        key=f"{key.as_of_date}/{key.task_instance_id}",
        origin_scope=old.source.scope if old and old.source else ("",) if old else batch.scope,
        version=version,
        decision=decision,
        reason=reason,
        manual_revision=old.manual_revision if old else None,
        correction_count=old.correction_count if old else None,
        deadline_override=latest.deadline_override if latest else None,
        current_priority=(
            engine.priority_overrides.get(latest.execution_id, old.spec.priority)
            if latest and old
            else None
        ),
        requires_worker_stop=requires_worker_stop(active),
        latest_ever_dispatched=latest.dispatch_seq > 0 if latest else None,
        latest_execution_id=latest.execution_id if latest else None,
        execution_number=latest.attempt if latest else None,
        outcome=latest.outcome if latest else None,
        state=old.state if old else None,
        updated=engine.state_changed_at.get((key, old.task_instance_version)) if old else None,
        execution=active.execution_id if active else None,
        worker=active.worker if active else None,
        sequence=latest.dispatch_seq if latest else None,
        accepted=active.accepted_at if active else None,
        stopping=active.stop_reason if active else None,
        # Compare the effective version shown to the operator. Automatic Seed
        # still ignores priority overrides when checking for duplicate inputs.
        same=bool(
            old and before == after and exclude_credential(old.spec) == exclude_credential(spec)
        ),
        before=before,
        after=after,
        downstream=sorted(
            k.task_instance_id
            for k in engine.graph.downstream.get(key, ())
            if consumers.permits_key(k)
        ),
    )


def register_window(view: RuntimeViews, command: HistoricalRequest) -> dict[str, Any]:
    """Bind the comparison to the exact runtime and all selected original versions.

    :param view: Single-writer scheduler service.
    :param command: Private historical request, including proposed dates.
    :returns: Either a read-only plan or the selected per-date submission identifiers.
    :raises ProtocolError: Stale, duplicate or unauthorized selection, or empty submission.
    :raises ValueError: Invalid command or cycle in the selected graph.
    :raises sqlite3.Error: Commit failed before dispatch.
    """
    engine = view.engine
    at = datetime.now(UTC)
    if command.confirmation:
        engine.advance_before(at)
    grants = json.dumps(
        dict(task_view=command.grants, task_execute=command.grants, read_temporary=[])
    )
    reader = RuntimeAccess(view, grants)
    consumers = RuntimeAccess(
        view,
        json.dumps(dict(task_view=command.downstream_grants or command.grants, read_temporary=[])),
    )
    rows: list[dict[str, Any]] = []
    selected = set(command.selected)
    chosen: list[SeedBatch] = []
    available: set[str] = set()
    invalid = False
    if len({b.as_of_date for b in command.days}) != len(command.days):
        raise ProtocolError("duplicate_business_date", 422)
    removed = list_removed_tasks(reader, command)
    for batch in command.days:
        if not set(batch.scope).intersection(command.grants):
            raise ProtocolError("folder_conflict", 403)
        tasks: list[TaskSpec] = []
        for spec in batch.tasks:
            old = engine.tasks.get(spec.key)
            limit = command.deadline
            conflict = bool(limit and spec.not_before and limit < spec.not_before)
            if limit and not conflict:
                spec = replace(spec, deadline=limit)
            row = build_comparison(reader, consumers, batch, spec, old)
            row["invalid_window"] = conflict
            if conflict:
                row["after"]["deadline"] = limit
                row["same"] = False
                if row["decision"] == "keep":
                    row["decision"] = "replace"
                    row["reason"] = "The proposed deadline precedes the earliest allowed start."
            rows.append(row)
            if row["decision"] == "choose":
                available.add(row["key"])
            if row["decision"] in ("add", "replace") or row["key"] in selected:
                invalid = invalid or conflict
                tasks.append(spec)
        for retired in removed.get(batch.as_of_date, []):
            row = build_comparison(reader, consumers, batch, retired.spec, retired)
            rows.append(
                dict(
                    row,
                    after=None,
                    same=False,
                    decision="keep",
                    invalid_window=False,
                    reason="The active template no longer generates this task.",
                )
            )
        if tasks:
            chosen.append(replace(batch, tasks=tuple(tasks)))
    # The local continuation credential is reissued between preview and commit.
    frozen = [
        encode_batch(replace(day, tasks=tuple(exclude_credential(task) for task in day.tasks)))
        for day in command.days
    ]
    token = sha256(
        json.dumps(
            [engine.source, command.grants, command.omitted_names, rows, frozen],
            default=str,
            sort_keys=True,
        ).encode()
    ).hexdigest()
    if not command.confirmation:
        return dict(items=rows, confirmation=token, source=engine.source, observed_at=at)
    if token != command.confirmation:
        raise ProtocolError("history_changed")
    if invalid:
        raise ProtocolError("inverted_window", 422)
    if not chosen or selected - available or len(selected) != len(command.selected):
        raise ProtocolError("invalid_selection", 422)
    specs = tuple(task for day in chosen for task in day.tasks)
    # A queued comparison would leave the confirmed keys open to a later rerun.
    if engine.has_graph_conflict(specs):
        raise ProtocolError("version_pending")
    engine.graph.plan_changes(specs)
    engine.commit_inputs(at, HistoricalWindow(tuple(chosen)))
    return dict(submitted=[d.seed_id for d in chosen])


def list_removed_tasks(
    reader: RuntimeAccess, command: HistoricalRequest
) -> dict[date, list[TaskInstance]]:
    """Locate obsolete keys without reaching into an unrelated portfolio.

    :param reader: Folder access for the acting operator.
    :param command: One selected portfolio window.
    :returns: Existing ordinary registrations absent from the new group definition.
    """
    days = {day.as_of_date: day for day in command.days}
    keys = {spec.key for day in command.days for spec in day.tasks}
    excluded = {"seeder", *command.omitted_names}
    result: dict[date, list[TaskInstance]] = {}
    for key, task in reader.engine.tasks.items():
        day = days.get(key.as_of_date)
        if (
            day
            and task.source
            and task.spec.task_id not in excluded
            and key not in keys
            and task.source.task_group_id == day.task_group_id
            and task.source.task_group_template_id == day.task_group_template_id
            and reader.permits_task(task, write=True)
        ):
            result.setdefault(key.as_of_date, []).append(task)
    return result
