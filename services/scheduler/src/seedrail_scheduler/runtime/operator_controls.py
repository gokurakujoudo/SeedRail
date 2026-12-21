"""Validate operator requests against the current attempt before changing the queue."""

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

    A first manual start and a forced rerun both bypass the start window and
    dependency tree for one attempt. Worker matching and timeouts still apply.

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
        outcome = STOP_ACTIONS[action]
        if active is not None:
            if active.dispatched_at is not None and action != ControlAction.CANCEL:
                rejected.append(f"{message} Stop execution {active.execution_id} first.")
                return
            # A cancellation event confirms that the simulated worker has stopped.
            runtime._finish_execution(task, outcome)
        elif task.phase in TERMINAL_STATES:
            rejected.append(f"{message} There is no pending or running work.")
        else:
            runtime._change_state(task, outcome, action)
        return

    if active is not None:
        rejected.append(f"{message} Stop execution {active.execution_id} first.")
        return
    if action == ControlAction.MARK_AS_READY and task.has_dispatched:
        rejected.append(f"{message} This task has run before. Use Force Rerun.")
        return
    if action == ControlAction.FORCE_RERUN and (
        not task.has_dispatched or task.phase not in TERMINAL_STATES
    ):
        rejected.append(
            f"{message} Force Rerun requires a finished attempt. Use Mark as Ready for a first run."
        )
        return

    runtime.queue_execution(task, action)
    task.retries_used = 0
    task.retry_at = task.decision = None
    runtime._change_state(task, TaskState.READY, f"An operator requested {action}.")
