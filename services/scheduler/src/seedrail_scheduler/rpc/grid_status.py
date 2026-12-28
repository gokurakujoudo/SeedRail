"""Project logical state timestamps and authorized attempt counts for the task grid."""

from seedrail_scheduler.domain.execution_records import TaskInstance

from .runtime_access import RuntimeAccess


def read_cell_status(reader: RuntimeAccess, versions: list[TaskInstance]) -> dict[str, object]:
    """Read the current state change and count attempts across the logical task.

    A change takes effect in the Scheduler frame that recorded it. Keep an
    unknown time empty. A partial count could pass for the lifetime total, so
    omit the count if an earlier version belongs to a protected folder.

    :param reader: Access to the current observation and verified folder grants.
    :param versions: Registered definitions of one visible task in activation order.
    :returns: State timestamp, detail restriction, retry time and lifetime count.
    :raises IndexError: No definition was supplied for the requested task.
    """
    task = versions[-1]
    identity = task.spec.key, task.task_instance_version
    detail = reader.permits_task(task, True)
    complete = detail and all(reader.permits_task(version, True) for version in versions[:-1])
    return dict(
        phase="history"
        if not task.active_id or reader.engine.executions[task.active_id].dispatch_seq
        else "future",
        state_changed_at=reader.engine.state_changed_at.get(identity),
        limited=not detail,
        retry_at=task.retry_at if detail else None,
        total_attempts=sum(len(version.attempts) for version in versions) if complete else None,
    )
