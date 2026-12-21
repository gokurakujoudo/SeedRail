"""Validate operator requests against the current attempt before changing the queue."""

from dataclasses import replace

from seedrail_scheduler.domain.execution_records import ControlAction, TaskControl
from seedrail_scheduler.domain.task_definitions import TERMINAL_STATES, TaskState

from .execution_lifecycle import ExecutionLifecycle

STOP_ACTIONS = {
    ControlAction.CANCEL: TaskState.CANCELLED,
    ControlAction.SKIP: TaskState.SKIPPED,
    ControlAction.ABOLISH: TaskState.ABOLISHED,
}


def apply_control(runtime: ExecutionLifecycle, event: TaskControl) -> None:
    """Apply a manual start or a confirmed stop to one logical task.

    Worker reports in this frame may have opened a retry. The action applies
    to the task's current attempt, including that retry.
    Mark as Ready promotes any attempt waiting for time or dependencies,
    including an automatic retry. Force Rerun creates a new execution for any
    terminal task, including one that closed before dispatch.
    Both bypass the start window and dependency tree for one attempt.

    :param runtime: Scheduler processing the current frame.
    :param event: Requested action and target instance.
    :returns: None. Rejected actions leave the current execution intact.
    """
    task = runtime.tasks.get(event.key)
    action = event.action
    rejected = runtime._frame.rejected
    if task is None:
        rejected.append(f"Cannot {action} {event.key}. The task has not been registered.")
        return
    active = runtime.executions.get(task.active_id)
    message = f"Cannot {action} {event.key} during {task.phase}."
    if action in STOP_ACTIONS:
        if active is None:
            rejected.append(f"{message} There is no pending or running work.")
            return
        if active.dispatched_at is not None and action != ControlAction.CANCEL:
            rejected.append(f"{message} Stop execution {active.execution_id} first.")
            return
        # A cancellation event confirms that the simulated worker has stopped.
        runtime._finish_execution(task, STOP_ACTIONS[action])
        return

    if action == ControlAction.MARK_AS_READY:
        if active is None:
            rejected.append(
                f"{message} No waiting execution remains. Use Force Rerun to start a new attempt."
            )
            return
        if active.state not in (TaskState.WAIT_TIME, TaskState.WAIT_DEPENDENCY):
            rejected.append(
                f"{message} Mark as Ready requires WaitTime or WaitDependency. "
                f"Current execution={active.execution_id}, state={active.state}."
            )
            return
    else:
        if task.state not in TERMINAL_STATES or active is not None:
            rejected.append(f"{message} Stop execution {task.active_id} first.")
            return
        active = runtime.queue_execution(task)
        # Each forced run has the full retry allowance from the task definition.
        task.retries_used = 0

    runtime.executions[active.execution_id] = replace(active, manual_action=action)
    task.retry_at = task.decision = None
    runtime._change_state(task, TaskState.READY, f"An operator requested {action}.")
