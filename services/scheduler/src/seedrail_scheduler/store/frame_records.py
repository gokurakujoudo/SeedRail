"""Update queryable runtime tables and publish notifications in the frame transaction."""

import sqlite3
from datetime import UTC

from pydantic import TypeAdapter
from seedrail_contracts.dependency_order import iterate_targets
from seedrail_contracts.seed_batches import ImportReceipt
from seedrail_scheduler.domain.execution_records import (
    ExecutionAccepted,
    TaskExecution,
    TaskInstance,
    WorkerUpdate,
)
from seedrail_scheduler.domain.frame_events import SchedulerFrame
from seedrail_scheduler.domain.status_events import StatusEvent
from seedrail_scheduler.runtime.scheduler_core import StepScheduler

_INSTANCE = TypeAdapter(TaskInstance)
_EXECUTION = TypeAdapter(TaskExecution)
_NOTICE = TypeAdapter(StatusEvent)


def save_instance(db: sqlite3.Connection, task: TaskInstance) -> None:
    """Store the version and its direct dependencies, including unresolved parents.

    :param db: Scheduler connection inside the frame transaction.
    :param task: Latest state of this specific version, possibly superseded.
    :returns: None. The original Seed stays in the input journal.
    :raises sqlite3.Error: The instance or dependency index cannot be written.
    """
    key = task.spec.key
    identity = (key.task_instance_id, key.as_of_date.isoformat(), task.task_instance_version)
    payload = _INSTANCE.dump_json(task, exclude={"source"}).decode()
    db.execute(
        """INSERT INTO task_versions VALUES(?,?,?,?,?,?)
           ON CONFLICT(task_instance_id,as_of_date,task_instance_version) DO UPDATE SET
           state=excluded.state, payload=excluded.payload""",
        (*identity, task.source.seed_id if task.source else None, task.state, payload),
    )
    db.executemany(
        """INSERT INTO dependency_edges VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING""",
        (
            (*identity, dep.task_instance_id, dep.as_of_date.isoformat())
            for dep in iterate_targets(task.spec.depends)
        ),
    )


def save_execution(db: sqlite3.Connection, execution: TaskExecution) -> None:
    """Persist one attempt and retain an outstanding intent until acknowledgement or closure.

    :param db: Scheduler connection in the active transaction.
    :param execution: Latest attempt snapshot.
    :returns: None.
    :raises sqlite3.Error: SQLite cannot save the attempt or its reservation.
    """
    eid = execution.execution_id
    db.execute(
        """INSERT INTO task_executions VALUES(?,?,?,?,?,?)
           ON CONFLICT(execution_id) DO UPDATE SET state=excluded.state, payload=excluded.payload""",
        (
            eid,
            execution.key.task_instance_id,
            execution.key.as_of_date.isoformat(),
            execution.task_instance_version,
            execution.state,
            _EXECUTION.dump_json(execution).decode(),
        ),
    )
    if (
        execution.worker is None
        or execution.accepted_at
        or execution.started_at
        or execution.finished_at
    ):
        db.execute("DELETE FROM dispatch_intents WHERE execution_id=?", (eid,))


def save_frame(
    db: sqlite3.Connection, runtime: StepScheduler, frame: SchedulerFrame, frame_id: int
) -> None:
    """Update only versions and executions touched by this frame.

    Accepting a dispatch leaves Ready unchanged. Re-evaluation can also change
    evidence without changing the state. Both still require a write.

    :param db: Connection inside the frame transaction.
    :param runtime: Scheduler just after its decisions settled.
    :param frame: Decisions waiting for commit.
    :param frame_id: Stable journal revision.
    :returns: None.
    :raises sqlite3.Error: SQLite rejected part of the transaction.
    """
    versions = {(event.key, event.task_instance_version) for event in frame.notifications}
    versions.update((key, runtime.tasks[key].task_instance_version) for key in frame.evaluations)
    versions.update(
        (runtime.executions[eid].key, runtime.executions[eid].task_instance_version)
        for eid in frame.recovered
    )
    for key, version in sorted(versions):
        save_instance(db, runtime.versions[key][version])
    ids = {e.execution_id for e in frame.notifications if e.execution_id is not None}
    ids.update(e.execution_id for e in frame.dispatches)
    ids.update(frame.stop_requests)
    ids.update(frame.recovered)
    ids.update(
        e.execution_id
        for e in frame.events
        if isinstance(e, WorkerUpdate) and e.execution_id in runtime.executions
    )
    ids.update(
        e.execution_id
        for e in frame.events
        if isinstance(e, ExecutionAccepted) and e.execution_id in runtime.executions
    )
    for eid in sorted(ids):
        save_execution(db, runtime.executions[eid])
    db.executemany(
        "INSERT OR REPLACE INTO dispatch_intents VALUES(?,?,?,?)",
        (
            (item.execution_id, frame_id, position, item.worker)
            for position, item in enumerate(frame.dispatches)
        ),
    )
    db.executemany(
        "INSERT INTO assignments VALUES(?,?,?,?)",
        [
            (
                item.execution_id,
                item.dispatch_seq,
                item.worker,
                frame.at.astimezone(UTC).isoformat(),
            )
            for item in frame.dispatches
        ],
    )
    db.executemany(
        "INSERT OR REPLACE INTO seed_results VALUES(?,?,?)",
        [
            (
                r.submission_id,
                r.key.task_instance_id,
                TypeAdapter(ImportReceipt).dump_json(r).decode(),
            )
            for r in frame.receipts
            if r.submission_id and r.key
        ],
    )
    db.executemany(
        "INSERT INTO hook_events(frame_id,topic,payload) VALUES(?,?,?)",
        (
            (frame_id, event.topic, _NOTICE.dump_json(event).decode())
            for event in frame.notifications
        ),
    )
