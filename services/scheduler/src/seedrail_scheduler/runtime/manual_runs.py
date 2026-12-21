"""Release a waiting execution or start a new attempt for a terminal task."""

from dataclasses import replace

from seedrail_scheduler.domain.execution_records import ControlAction, TaskInstance
from seedrail_scheduler.domain.task_definitions import TERMINAL_STATES, TaskState

from .execution_lifecycle import ExecutionLifecycle


def request_run(runtime: ExecutionLifecycle, task: TaskInstance, action: ControlAction) -> None:
    """Bypass the start window and dependency checks for one execution.

    Mark as Ready keeps the waiting execution, including an automatic retry.
    Force Rerun starts a fresh attempt with its full retry allowance.

    :param runtime: Scheduler processing the current frame.
    :param task: Registered instance after processing worker reports.
    :param action: Mark as Ready or Force Rerun.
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
        if task.state not in TERMINAL_STATES or active is not None:
            rejected.append(f"{message} Stop execution {task.active_id} first.")
            return
        active = runtime.queue_execution(task)
        # Each forced run has the full retry allowance from the task definition.
        task.retries_used = 0

    runtime.executions[active.execution_id] = replace(active, manual_action=action)
    task.retry_at = task.decision = None
    runtime.change_state(task, TaskState.READY, f"An operator requested {action}.")
