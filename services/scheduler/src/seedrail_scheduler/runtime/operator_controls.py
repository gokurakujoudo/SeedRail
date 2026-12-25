"""Validate operator requests against the current attempt before changing the queue."""

from dataclasses import replace

from seedrail_contracts.task_definitions import TaskState
from seedrail_scheduler.domain.execution_records import ControlAction, TaskControl

from .execution_lifecycle import ExecutionLifecycle
from .manual_runs import request_run
from .pause_controls import apply_hold

STOP_ACTIONS = {
    ControlAction.CANCEL: TaskState.CANCELLED,
    ControlAction.SKIP: TaskState.SKIPPED,
}


def apply_control(runtime: ExecutionLifecycle, event: TaskControl) -> None:
    """Apply a manual run, stop or withdrawal to a logical task.

    Worker reports in this frame may have opened a retry. The action applies
    to the task's current attempt, including that retry.
    Abolish withdraws all successful results without closing an execution.

    :param runtime: Scheduler processing the current frame.
    :param event: Requested action and target instance.
    :returns: None. Rejected actions leave the current execution intact.
    """
    task = runtime.tasks.get(event.key)
    action = event.action
    rejected = runtime.current_frame.rejected
    if event.key in runtime.switching:
        rejected.append(f"Cannot {action} {event.key} while its version is changing.")
        return
    if task is None:
        rejected.append(f"Cannot {action} {event.key}. The task has not been registered.")
        return
    if event.expected_version is not None and event.expected_version != task.task_instance_version:
        rejected.append(
            f"Refresh {event.key}. Requested version {event.expected_version}, current version {task.task_instance_version}."
        )
        return
    if action in (ControlAction.PAUSE, ControlAction.RESUME):
        apply_hold(runtime, task, action)
        return
    active = runtime.executions[task.active_id] if task.active_id is not None else None
    if guard := event.guarded_binding:
        if not active or active.execution_id != guard.execution_id:
            rejected.append(f"Execution {guard.execution_id} ended. Refresh the Worker view.")
            return
        if active.worker != guard.worker or active.dispatch_seq != guard.dispatch_seq:
            rejected.append(
                f"Execution {guard.execution_id} was reassigned. Refresh the Worker view."
            )
            return
        if active.stop_reason:
            rejected.append(f"Execution {guard.execution_id} is already stopping.")
            return
    message = f"Cannot {action} {event.key} during {task.state}."
    if action == ControlAction.ABOLISH:
        if task.state != TaskState.SUCCESS:
            rejected.append(f"{message} Only a task in Success can be abolished.")
            return
        runtime.change_state(
            task,
            TaskState.ABOLISHED,
            f"An operator withdrew all successful results through attempt {len(task.attempts)}.",
        )
        return
    if action in STOP_ACTIONS:
        if active is None:
            rejected.append(f"{message} There is no pending or running work.")
            return
        if active.dispatched_at is not None and action != ControlAction.CANCEL:
            rejected.append(f"{message} Stop execution {active.execution_id} first.")
            return
        if active.worker and runtime.workers[active.worker].managed:
            runtime.executions[active.execution_id] = replace(active, stop_reason="cancel")
            runtime.current_frame.stop_requests.append(active.execution_id)
            return
        # A cancellation event confirms that the simulated worker has stopped.
        runtime.finish_execution(task, STOP_ACTIONS[action])
        return

    request_run(runtime, task, action, event.priority)
