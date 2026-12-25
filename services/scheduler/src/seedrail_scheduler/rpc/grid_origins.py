"""Match active grid versions to their original, acknowledged registration."""

import json
from typing import Any

from .grid_scope import GridScope


def read_origins(scope: GridScope) -> dict[str, Any]:
    """Collect private identities for matching to Management's continuation journal.

    :param scope: Permitted cells of the same Scheduler observation.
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
