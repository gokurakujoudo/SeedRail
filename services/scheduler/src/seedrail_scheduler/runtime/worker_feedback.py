"""Apply worker reports to dispatched attempts and evaluate normal process exits."""

from dataclasses import replace

from seedrail_contracts.task_definitions import TaskState
from seedrail_scheduler.domain.execution_records import (
    DispatchExpired,
    ExecutionAccepted,
    ExecutionFinished,
    ExecutionStarted,
    ExecutionSuperseded,
)
from seedrail_scheduler.domain.frame_events import TaskWakeup

from .execution_lifecycle import ExecutionLifecycle


def record_feedback(
    runtime: ExecutionLifecycle,
    event: ExecutionAccepted
    | ExecutionStarted
    | ExecutionFinished
    | DispatchExpired
    | ExecutionSuperseded,
) -> None:
    """Update the active attempt, ignoring repeated and superseded reports.

    An exit exactly at the timeout wins. Check elapsed time here as well as
    in the timer handler because the start report can arrive with the exit.

    :param runtime: Scheduler processing the current frame.
    :param event: Worker report or confirmed replacement for an execution ID.
    :returns: None. Inconsistent reports appear in the frame diagnostics.
    """
    eid = event.execution_id
    execution = runtime.executions.get(eid)
    if execution is None:
        runtime.current_frame.rejected.append(
            f"Cannot apply {type(event).__name__}. Execution {eid} is unknown."
        )
        return
    task = runtime.tasks[execution.key]
    if task.active_id != eid:
        return  # Ignore duplicate reports for a closed attempt.
    if isinstance(event, ExecutionSuperseded):
        if execution.key not in runtime.switching:
            runtime.current_frame.rejected.append(f"Execution {eid} has no pending version change.")
            return
        outcome = (
            TaskState.ERROR
            if execution.state == TaskState.PAUSED or execution.dispatch_seq
            else TaskState.ABOLISHED
        )
        runtime.finish_execution(
            task,
            outcome,
            superseded=True,
            error=f"Execution {eid} of {task.spec.key} was superseded by a new task instance version.",
        )
        return
    if execution.dispatched_at is None:
        runtime.current_frame.rejected.append(
            f"Cannot apply {type(event).__name__} to execution {eid} before dispatch."
        )
        return
    deadline = (
        None if execution.manual_action else execution.deadline_override or task.spec.deadline
    )
    if isinstance(event, ExecutionAccepted):
        if not execution.accepted_at and not execution.started_at:
            runtime.executions[eid] = replace(execution, accepted_at=runtime.current_frame.at)
    elif isinstance(event, ExecutionStarted):
        if execution.started_at:
            return
        start = event.actual_start or runtime.current_frame.at
        if not execution.dispatched_at <= start <= runtime.current_frame.at:
            runtime.current_frame.rejected.append(
                f"Execution {eid} reported a start at {start}. Expected a time between {execution.dispatched_at} and {runtime.current_frame.at}."
            )
            return
        runtime.executions[eid] = replace(execution, started_at=start)
        if deadline and start > deadline:
            runtime.current_frame.reconcile.append(eid)
            runtime.current_frame.warnings.append(
                f"Execution {eid} started at {start}, after its deadline of {deadline}. Check the worker clock."
            )
        runtime.change_state(task, TaskState.RUNNING, f"Execution {eid} started at {start}.")
        if task.spec.timeout:
            end = start + task.spec.timeout
            runtime.queue_event(
                max(runtime.current_frame.at, end),
                TaskWakeup(task.spec.key, "timeout", eid, task.task_instance_version),
            )
    elif isinstance(event, DispatchExpired):
        if execution.started_at or not deadline or runtime.current_frame.at <= deadline:
            runtime.current_frame.rejected.append(
                f"Cannot expire execution {eid} at {runtime.current_frame.at}. Deadline={deadline}, started_at={execution.started_at}."
            )
            return
        runtime.finish_execution(task, TaskState.OVERDUE)
    elif event.error is not None:
        runtime.finish_execution(task, TaskState.ERROR, error=event.error)
    elif not execution.started_at:
        runtime.current_frame.rejected.append(
            f"Cannot record exit code {event.exit_code} for execution {eid} before the worker confirms a start."
        )
    elif task.spec.timeout and runtime.current_frame.at - execution.started_at > task.spec.timeout:
        # A delayed start report and the exit may arrive together after the timeout.
        runtime.finish_execution(
            task,
            TaskState.ERROR,
            exit_code=event.exit_code,
            error=f"Execution {eid} exceeded its timeout of {task.spec.timeout}.",
        )
    else:
        codes = task.spec.expected_exit_codes
        accepted = codes is None or event.exit_code in codes
        outcome = TaskState.SUCCESS if accepted else TaskState.FAILURE
        runtime.finish_execution(task, outcome, exit_code=event.exit_code)
