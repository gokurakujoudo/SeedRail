"""Classify a proposed market revision against the full dispatch and intervention trail."""

from collections.abc import Mapping

from seedrail_contracts.seed_batches import SeedBatch
from seedrail_contracts.task_definitions import TaskSpec, TaskState
from seedrail_scheduler.domain.execution_records import TaskExecution, TaskInstance


def decide_revision(
    batch: SeedBatch,
    spec: TaskSpec,
    versions: list[TaskInstance],
    executions: Mapping[int, TaskExecution],
) -> tuple[str, str]:
    """Protect human decisions and real attempts, including rejected dispatches.

    Superseded first waits never ran. Their system-generated Abolished records
    alone do not prevent another automatic change.

    :param batch: Proposed group and folder.
    :param spec: Resolved candidate including any deadline override.
    :param versions: Committed versions in activation order.
    :param executions: Durable execution history indexed by global ID.
    :returns: Action and reason. Automatic continuations retain every choice row.
    """
    if not versions:
        return "add", "This business date has no registration for the task."
    task = versions[-1]
    if spec.task_id == "seeder":
        return "choose", "A continuation already exists for this group and date."
    if task.source and (
        batch.scope != task.source.scope
        or batch.task_group_id != task.source.task_group_id
        or batch.task_group_template_id != task.source.task_group_template_id
    ):
        return "choose", "The existing task belongs to a different group or folder."
    if task.state == TaskState.PAUSED:
        return "choose", "The current execution is paused."
    for version in reversed(versions):
        if version.manual_revision or version.registered_priority is not None:
            return "choose", "An operator has intervened on this task."
        run = executions[version.attempts[-1]]
        if len(version.attempts) > 1 or run.dispatch_seq:
            return "choose", "This task has a previous attempt or dispatch."
        if version is task:
            if not version.active_id:
                return "choose", f"The latest execution closed as {task.state}."
        elif version.state != TaskState.ABOLISHED:
            return "choose", "An earlier version has a recorded result."
    if task.get_registered_spec() == spec:
        return "keep", "The waiting definition is unchanged."
    return "replace", "The first wait has no dispatch or operator intervention."
