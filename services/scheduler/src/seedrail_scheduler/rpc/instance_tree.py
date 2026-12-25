"""Group visible logical instances before paginating the monitoring tree."""

from collections import defaultdict

from seedrail_scheduler.domain.execution_records import TaskInstance

from .grid_status import read_cell_status
from .runtime_access import RuntimeAccess


def summarize_instance(reader: RuntimeAccess, task: TaskInstance) -> dict[str, object]:
    """Expose a leaf and the links authorized for its frozen folder.

    :param reader: Current desk permissions and Scheduler observation.
    :param task: Current version of a visible logical instance.
    :returns: A compact row. Only formal tasks with execution access supply an
        execution reference for loading Seeder parameters on demand.
    """
    key = task.spec.key
    temporary = reader.is_temporary_task(key)
    source = None if temporary else task.source
    status = read_cell_status(reader, reader.engine.versions[key])
    config = bool(
        source and set(reader.grants["task_group_config_view"]).intersection(source.scope)
    )
    seeding = bool(source and not status["limited"])
    return dict(
        key=key,
        group=source.task_group_id if source else None,
        temporary=temporary,
        version=task.task_instance_version,
        state=task.state,
        state_changed_at=status["state_changed_at"],
        total_attempts=status["total_attempts"],
        limited=status["limited"],
        configurable=config,
        template=source.task_group_template_id if source and (config or seeding) else None,
        latest_id=task.attempts[-1] if seeding else None,
    )


def group_instances(
    reader: RuntimeAccess, rows: list[TaskInstance], offset: int, limit: int
) -> dict[str, object]:
    """Keep each task's complete visible date history on a single page.

    :param reader: Access grants for one committed Scheduler revision.
    :param rows: Filtered current versions in scope.
    :param offset: Number of visible groups to skip.
    :param limit: Maximum number of groups to return.
    :returns: Group and instance totals plus the requested groups ordered by
        identifier, task ID and descending business date. Temporary commands
        never share a heading with a formal task group named temporary.
    """
    groups: dict[tuple[bool, str], list[TaskInstance]] = defaultdict(list)
    for task in rows:
        temporary = reader.is_temporary_task(task.spec.key)
        group = task.source.task_group_id if task.source and not temporary else ""
        groups[temporary, group].append(task)
    items: list[dict[str, object]] = []
    for name in sorted(groups)[offset : offset + limit]:
        tasks = sorted(
            groups[name],
            key=lambda t: (t.spec.key.task_instance_id, -t.spec.key.as_of_date.toordinal()),
        )
        items.extend(summarize_instance(reader, task) for task in tasks)
    return reader.view.stamp_view(total=len(rows), group_total=len(groups), items=items)
