"""Release a waiting execution or start a new attempt for a terminal task."""

from dataclasses import replace

from seedrail_contracts.task_definitions import CLOSED_STATES, TaskState
from seedrail_scheduler.domain.execution_records import ControlAction, TaskExecution, TaskInstance
from seedrail_scheduler.domain.frame_events import StateChange
from seedrail_scheduler.domain.status_events import record_instance

from .execution_lifecycle import ExecutionLifecycle


def remaining_retries(task: TaskInstance, attempt: TaskExecution) -> int:
    """Count automatic retries still available if the current execution fails.

    A new recovery round resets the allowance while retaining the version's
    execution numbers. A forced execution keeps its policy through a later pause.

    :param task: Instance with the current round's retry counter.
    :param attempt: Execution whose failure the operator is considering.
    :returns: The same allowance for the confirmation and the committed receipt.
    """
    return 0 if attempt.forced_rerun else task.spec.retries - task.retries_used


def get_priority(runtime: ExecutionLifecycle, task: TaskInstance) -> int:
    """Resolve precedence for an active attempt or a new independent run.

    :param runtime: Scheduler owning the recovery choices.
    :param task: Definition and its active execution, if any.
    :returns: Attempt precedence while active, otherwise the version default.
    """
    return runtime.priority_overrides.get(task.active_id or 0, task.spec.priority)


def revise_priority(runtime: ExecutionLifecycle, task: TaskInstance, value: int) -> TaskInstance:
    """Apply a priority-only version without rerunning the template or importing a new Seed.

    :param runtime: Single writer processing the validated command.
    :param task: Existing terminal task or undispatched wait.
    :param value: New dispatch priority, distinct from the current value.
    :returns: Published version awaiting its first manual execution.
    """
    key = task.spec.key
    reason = f"Dispatch priority for {key} changed from {get_priority(runtime, task)} to {value}."
    if task.active_id is not None:
        outcome = TaskState.ERROR if task.phase == TaskState.PAUSED else TaskState.ABOLISHED
        runtime.finish_execution(task, outcome, superseded=True, error=reason)
    history = runtime.graph.versions[key]
    current = TaskInstance(
        replace(task.spec, priority=value),
        task_instance_version=len(history),
        source=task.source,
        registered_priority=task.get_registered_spec().priority,
    )
    # A manual release bypasses the seed-only initial state and skip expression.
    current.state = TaskState.INITIALIZED
    history.append(current)
    runtime.tasks[key] = current
    frame = runtime.current_frame
    frame.changes.append(StateChange(key, task.state, current.state, reason))
    record_instance(frame.notifications, current, task.state, reason)
    return current


def request_run(
    runtime: ExecutionLifecycle,
    task: TaskInstance,
    action: ControlAction,
    priority: int | None,
) -> None:
    """Bypass the start window and dependency checks for one execution.

    A priority change creates a fresh version. Otherwise a release keeps the
    pending execution, including a delayed retry. A forced run never retries.

    :param runtime: Scheduler processing the current frame.
    :param task: Registered instance after processing worker reports.
    :param action: Mark as Ready or Force Rerun.
    :param priority: Optional override for this task and business date.
    :returns: None. The frame records rejected requests without changing the task.
    """
    rejected = runtime.current_frame.rejected
    active = runtime.executions[task.active_id] if task.active_id is not None else None
    message = f"Cannot {action} {task.spec.key} during {task.state}."
    if action == ControlAction.MARK_AS_READY:
        if active is None:
            rejected.append(
                f"{message} No waiting execution remains. Use Force Rerun to start a new attempt."
            )
            return
        if active.state not in (TaskState.WAIT_TIME, TaskState.WAIT_DEPENDENCY, TaskState.PAUSED):
            rejected.append(
                f"{message} Mark as Ready requires WaitTime, WaitDependency or Paused. "
                f"Current execution={active.execution_id}, state={active.state}."
            )
            return
    else:
        if task.state not in CLOSED_STATES or active is not None:
            rejected.append(f"{message} Stop execution {task.active_id} first.")
            return
    if priority is not None and priority != get_priority(runtime, task):
        task = revise_priority(runtime, task, priority)
        active = None
    if active is None:
        task.retry_deadline = None
        active = runtime.queue_execution(task)

    runtime.executions[active.execution_id] = replace(
        active,
        manual_action=action,
        forced_rerun=active.forced_rerun or action == ControlAction.FORCE_RERUN,
    )
    task.retry_at = task.decision = None
    runtime.change_state(task, TaskState.READY, f"An operator requested {action}.")
