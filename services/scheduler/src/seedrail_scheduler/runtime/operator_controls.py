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

    Mark as Ready promotes the existing waiting attempt. Only Force Rerun
    allocates another execution. Both bypass the start window and dependency
    tree once. Worker matching and timeouts still apply.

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
    if task.phase == TaskState.ABOLISHED:
        rejected.append(f"{message} This task has been retired.")
        return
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
                f"{message} No waiting execution remains. Use Force Rerun for a completed run."
            )
            return
        if active.attempt != 1 or task.phase not in (
            TaskState.INITIALIZED,
            TaskState.WAIT_TIME,
            TaskState.WAIT_DEPENDENCY,
        ):
            rejected.append(
                f"{message} Only the first waiting execution can be marked ready. "
                f"Current execution={active.execution_id}."
            )
            return
    else:
        if active is not None:
            rejected.append(f"{message} Stop execution {active.execution_id} first.")
            return
        if not task.has_dispatched or task.phase not in TERMINAL_STATES:
            rejected.append(f"{message} Force Rerun requires a previously dispatched execution.")
            return
        active = runtime.queue_execution(task)
        task.retries_used = 0

    runtime.executions[active.execution_id] = replace(active, manual_action=action)
    task.retry_at = task.decision = None
    runtime._change_state(task, TaskState.READY, f"An operator requested {action}.")
