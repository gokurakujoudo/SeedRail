"""Match active grid versions to their original, acknowledged registration."""

import json
from datetime import date
from typing import Any

from seedrail_contracts.task_definitions import InstanceKey

from .grid_scope import GridScope


def read_origins(scope: GridScope, selected: set[InstanceKey]) -> dict[str, Any]:
    """Collect private identities for matching to Management's continuation journal.

    :param scope: Permitted cells of the same Scheduler observation.
    :param selected: Children in this response. Their Seeder may be in another part.
    :returns: Creation receipts and visible Seeder attempts. Management removes
        the private identifiers before sending the result to the browser.
    :raises sqlite3.Error: The local registration journal cannot be read.
    """
    reader = scope.reader
    engine = reader.engine
    attempts: dict[int, dict[str, Any]] = {}
    registrations: list[tuple[str, str, str, int]] = []
    for key in scope.chosen - scope.masked - scope.planned.keys():
        task = engine.tasks[key]
        source = task.source
        if not source or not source.submission_id or not source.submission_id.startswith("desk."):
            continue
        submission = source.submission_id
        if task.spec.task_id == "seeder":
            for eid in task.attempts:
                execution = engine.executions[eid]
                if execution.dispatched_at:
                    attempts[eid] = dict(
                        parent=submission[5:],
                        key=key,
                        version=task.task_instance_version,
                        number=execution.attempt,
                        detail=reader.permits_task(task, True),
                    )
        if key in selected:
            registrations.append(
                (submission, key.task_instance_id, str(key.as_of_date), task.task_instance_version)
            )
    # Check all visible candidates in one indexed join. A missing receipt or a manual
    # priority revision cannot substantiate creation of the current definition.
    children = [
        dict(submission=submission[5:], key=dict(task_instance_id=name, as_of_date=day))
        for submission, name, day in engine.operations.db.execute(
            """SELECT r.id, r.task, json_extract(c.value,'$[2]')
            FROM json_each(?) AS c CROSS JOIN seed_results AS r
            ON r.id=json_extract(c.value,'$[0]') AND r.task=json_extract(c.value,'$[1]')
            WHERE json_extract(r.receipt,'$.status') IN ('added','replaced')
              AND json_extract(r.receipt,'$.key.as_of_date')=json_extract(c.value,'$[2]')
              AND json_extract(r.receipt,'$.task_instance_version')=json_extract(c.value,'$[3]')""",
            (json.dumps(registrations),),
        )
    ]
    return dict(attempts=attempts, children=children)


def read_registrations(
    scope: GridScope, group: str, start: date | None, end: date | None
) -> dict[str, Any]:
    """Match historical cell versions to final receipts in the same observation.

    A priority edit inherits the old submission without registering a new Seed.
    A reservation has no effective version until the whole batch can activate.

    :param scope: Authorized cells on the current page.
    :param group: Requested group identifier, empty on a dependency grid.
    :param start: Inclusive lower business date.
    :param end: Inclusive upper business date.
    :returns: Private receipt facts and outstanding submissions for Management.
    :raises sqlite3.Error: The committed receipt index could not be read.
    """
    reader = scope.reader
    engine = reader.engine
    visible = set(reader.grants.get("read_formal", ()))
    if not group or not visible:
        return {}
    waiting = {
        batch.submission_id: str(batch.as_of_date)
        for batch in engine.list_pending_batches()
        if batch.submission_id
        and batch.task_group_id == group
        and visible.intersection(batch.scope)
        and (not start or batch.as_of_date >= start)
        and (not end or batch.as_of_date <= end)
    }
    candidates: list[dict[str, Any]] = []
    incomplete = False
    for key in sorted(scope.chosen - scope.masked - scope.planned.keys()):
        versions = engine.versions[key]
        if not reader.permits_task(versions[-1], True) or reader.is_temporary_task(key):
            continue
        for index, task in enumerate(versions):
            source = task.source
            if (
                task.registered_priority is not None
                or not reader.permits_task(task, True)
                or (source and source.task_group_id != group)
            ):
                continue
            if not source or not source.submission_id:
                incomplete = True
                continue
            queued_at = engine.executions[task.attempts[0]].queued_at
            candidates.append(
                dict(
                    submission=source.submission_id,
                    task=key.task_instance_id,
                    day=str(key.as_of_date),
                    version=index,
                    restricted=index > 0 and not reader.permits_task(versions[index - 1], True),
                    activated=queued_at.isoformat() if queued_at else "",
                )
            )
    # Match on the complete key, submission and exact activated version. One
    # indexed query avoids per-attempt requests and never returns command text.
    confirmed = {
        row[0]
        for row in engine.operations.db.execute(
            """SELECT c.key FROM json_each(?) c CROSS JOIN seed_results r
            ON r.id=json_extract(c.value,'$.submission') AND r.task=json_extract(c.value,'$.task')
            WHERE json_extract(r.receipt,'$.submission_id')=r.id
            AND json_extract(r.receipt,'$.key.task_instance_id')=r.task
            AND json_extract(r.receipt,'$.key.as_of_date')=json_extract(c.value,'$.day')
            AND json_extract(r.receipt,'$.task_instance_version')=json_extract(c.value,'$.version')
            AND json_extract(r.receipt,'$.status')=CASE json_extract(c.value,'$.version')
                WHEN 0 THEN 'added' ELSE 'replaced' END""",
            (json.dumps(candidates),),
        )
    }
    return dict(
        waiting=waiting,
        dates=sorted({str(k.as_of_date) for k in scope.chosen - scope.planned.keys()}),
        changes=[row for i, row in enumerate(candidates) if i in confirmed],
        incomplete=incomplete or len(confirmed) != len(candidates),
    )
