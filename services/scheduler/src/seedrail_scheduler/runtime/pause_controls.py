"""Hold and resume an existing attempt without changing its original schedule."""

from seedrail_scheduler.domain.execution_records import ControlAction, TaskInstance
from seedrail_scheduler.domain.task_definitions import TaskState

from .execution_lifecycle import ExecutionLifecycle


def apply_hold(runtime: ExecutionLifecycle, task: TaskInstance, action: ControlAction) -> None:
    """Pause before release or resume through normal evaluation in the same frame.

    A hold preserves the attempt, retry budget and absolute time bounds.
    A resume can expire the attempt immediately if its deadline has passed.

    :param runtime: Scheduler processing the operator request.
    :param task: Registered instance targeted by the desk.
    :param action: Pause or resume request.
    :returns: None. Invalid transitions leave the execution unchanged.
    """
    if action == ControlAction.PAUSE:
        if task.state not in (
            TaskState.INITIALIZED,
            TaskState.WAIT_TIME,
            TaskState.WAIT_DEPENDENCY,
        ):
            runtime.current_frame.rejected.append(
                f"Cannot pause {task.spec.key} during {task.state}. "
                "Pause is available only in Initialized, WaitTime or WaitDependency."
            )
            return
        task.decision = None
        runtime.change_state(task, TaskState.PAUSED, "An operator paused the task.")
        return
    if task.state != TaskState.PAUSED:
        runtime.current_frame.rejected.append(
            f"Cannot resume {task.spec.key} during {task.state}. Only paused tasks can resume."
        )
        return
    runtime.change_state(task, TaskState.WAIT_TIME, "An operator resumed the original schedule.")
    runtime.activate_task(task)
