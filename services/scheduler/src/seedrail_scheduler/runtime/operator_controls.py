"""Validate operator requests against the current attempt before changing the queue."""

from dataclasses import replace

from seedrail_contracts.task_definitions import SUCCESS_GROUP, TaskState
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ResultCorrection,
    TaskControl,
    TaskInstance,
)
from seedrail_scheduler.domain.status_events import record_execution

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
    A correction always addresses the execution the operator inspected.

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
    eid = task.attempts[-1]
    if (
        event.expected_execution_id not in (None, eid)
        or event.expected_state not in (None, task.state)
        or event.expected_correction not in (None, task.correction_count)
    ):
        rejected.append(
            f"Refresh {event.key}. Execution {eid} is now {task.state} after "
            f"{task.correction_count} corrections."
        )
        return
    before = len(rejected)
    apply_action(runtime, task, event)
    if before == len(rejected):
        runtime.tasks[event.key].manual_revision += 1


def apply_action(runtime: ExecutionLifecycle, task: TaskInstance, event: TaskControl) -> None:
    """Apply the selected action after checking the displayed version and attempt.

    :param runtime: Single writer processing the frame.
    :param task: Current definition for the logical key.
    :param event: Operator request to validate against the current state.
    :returns: None. Rejections are recorded in the frame.
    """
    action = event.action
    rejected = runtime.current_frame.rejected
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
    message = f"Cannot {action} {event.key} during {task.state}."
    if action in (ControlAction.ABOLISH, ControlAction.MARK_AS_SUCCESS):
        correct_result(runtime, task, event)
        return
    if action == ControlAction.INTERRUPT:
        if not active or task.state != TaskState.RUNNING or active.stop_reason:
            rejected.append(
                f"{message} Only a running execution without a pending stop can be interrupted."
            )
        elif active.worker and runtime.workers[active.worker].managed:
            runtime.executions[active.execution_id] = replace(active, stop_reason="interrupt")
            runtime.current_frame.stop_requests.append(active.execution_id)
        else:
            runtime.finish_execution(task, TaskState.INTERRUPTED)
        return
    if action in STOP_ACTIONS:
        if active is None:
            rejected.append(f"{message} There is no pending or running work.")
            return
        if active.stop_reason:
            rejected.append(f"Execution {active.execution_id} is already stopping.")
            return
        if active.dispatch_seq and action != ControlAction.CANCEL:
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


def correct_result(runtime: ExecutionLifecycle, task: TaskInstance, event: TaskControl) -> None:
    """Correct the effective result without manufacturing a Worker completion.

    :param runtime: Writer that owns dispatch reservations and downstream notifications.
    :param task: Current definition with at least one queued execution.
    :param event: External reconciliation or withdrawal.
    :returns: None. Invalid corrections leave both execution and instance unchanged.
    """
    frame = runtime.current_frame
    eid = task.attempts[-1]
    previous = runtime.executions[eid]
    withdraw = event.action == ControlAction.ABOLISH
    message = f"Cannot {event.action} {event.key} during {task.state}."
    if withdraw and task.state not in SUCCESS_GROUP:
        frame.rejected.append(f"{message} Only a task in SuccessGroup can be abolished.")
        return
    if not withdraw and task.state in SUCCESS_GROUP:
        frame.rejected.append(f"{message} Execution {eid} already counts as successful.")
        return
    if not withdraw and not event.reason.strip():
        frame.rejected.append(f"{message} Describe the external reconciliation.")
        return
    if task.active_id and previous.worker:
        frame.rejected.append(f"{message} Wait for Worker confirmation on execution {eid}.")
        return
    state = TaskState.ABOLISHED if withdraw else TaskState.MANUALLY_SUCCEEDED
    reason = event.reason.strip() or f"{event.principal} withdrew execution {eid}."
    correction = ResultCorrection(event.principal, frame.at, reason, task.state, state)
    corrected = runtime.executions[eid] = replace(
        previous,
        state=state,
        finished_at=previous.finished_at or frame.at,
        corrections=(*previous.corrections, correction),
    )
    task.active_id = task.retry_at = task.decision = None
    record_execution(frame.notifications, corrected, previous.state, reason)
    runtime.change_state(task, state, reason, corrected)
