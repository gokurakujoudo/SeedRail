"""Describe ordered facts for separate execution and logical instance subscribers."""

from dataclasses import dataclass
from enum import StrEnum

from seedrail_contracts.release_rules import skips_continuation
from seedrail_contracts.task_definitions import InstanceKey, TaskState

from .execution_records import TaskExecution, TaskInstance


def resolve_completion(
    task: TaskInstance, outcome: TaskState, code: int | None, superseded: bool, reason: str
) -> tuple[TaskState, str]:
    """Translate the reserved continuation outcomes before retry evaluation.

    :param task: Definition owning this execution.
    :param outcome: Worker or scheduler outcome.
    :param code: Main process exit code.
    :param superseded: Whether a replacement actually stopped the execution.
    :param reason: Existing explanation for this result.
    :returns: Final execution state and reason for audit events.
    """
    if task.spec.task_id == "seeder":
        if superseded:
            return TaskState.CANCELLED, "Cancelled to replace this Seeder."
        if skips_continuation(code, outcome):
            return TaskState.SKIPPED, "The task group is inactive. No tasks were seeded."
    return outcome, reason


class HookTopic(StrEnum):
    """Separate Worker completions, effective results and automatic retries."""

    EXECUTION_CREATED = "execution.created"
    EXECUTION_CHANGED = "execution.status_changed"
    INSTANCE_CREATED = "instance.created"
    INSTANCE_CHANGED = "instance.status_changed"
    INSTANCE_FAILED_RUN = "instance.run_failed"


@dataclass(frozen=True)
class StatusEvent:
    """Describe a single fact at the point of change, before subsequent frame actions.

    :param topic: Subscription category.
    :param action: Business action such as automatic_retry_started.
    :param key: Stable logical task and business date.
    :param task_instance_version: Definition revision that produced this fact.
    :param execution_id: Related execution, absent for instance creation.
    :param before: Previous state, absent only at creation.
    :param after: New state, absent when reporting only a failed run.
    :param reason: Explanation captured at the transition.
    :param outcome: Result of the completed attempt, independent of visible instance state.
    :param exit_code: Actual normal process exit code, if available.
    """

    topic: HookTopic
    action: str
    key: InstanceKey
    task_instance_version: int
    execution_id: int | None
    before: TaskState | None
    after: TaskState | None
    reason: str
    outcome: TaskState | None = None
    exit_code: int | None = None


def record_execution(
    events: list[StatusEvent],
    execution: TaskExecution,
    before: TaskState | None,
    reason: str,
    superseded: bool = False,
) -> None:
    """Capture creation and each real transition of a single execution.

    :param events: Append-only notifications for the open frame.
    :param execution: Execution after the change.
    :param before: Previous state, or None at allocation.
    :param reason: Why the scheduler updated the execution.
    :param superseded: Whether a definition replacement caused this stop.
    :returns: None. Repeated evaluations of an unchanged state emit nothing.
    """
    if execution.state != before:
        events.append(
            StatusEvent(
                HookTopic.EXECUTION_CREATED if before is None else HookTopic.EXECUTION_CHANGED,
                "created" if before is None else "superseded" if superseded else "status_changed",
                execution.key,
                execution.task_instance_version,
                execution.execution_id,
                before,
                execution.state,
                reason,
                execution.outcome,
                execution.exit_code,
            )
        )


def record_instance(
    events: list[StatusEvent],
    task: TaskInstance,
    before: TaskState | None,
    reason: str,
    completed: TaskExecution | None = None,
) -> None:
    """Publish visible changes with the precise cause and the relevant execution ID.

    An automatic retry replaces the failed execution before the instance enters
    WaitTime. Its status event names the new attempt and preserves the old outcome.

    :param events: Notifications for this frame.
    :param task: Instance after updating the latest execution.
    :param before: Previously visible state, or None on the first version.
    :param reason: Explanation of this transition.
    :param completed: Attempt that triggered the transition or retry, when present.
    :returns: None.
    """
    retry = completed is not None and task.active_id is not None
    if before != task.state:
        events.append(
            StatusEvent(
                HookTopic.INSTANCE_CREATED if before is None else HookTopic.INSTANCE_CHANGED,
                "automatic_retry_started"
                if retry
                else "created"
                if before is None
                else "status_changed",
                task.spec.key,
                task.task_instance_version,
                task.active_id
                if task.active_id is not None
                else completed.execution_id
                if completed
                else None,
                before,
                task.state,
                reason,
                completed.outcome if completed else None,
                completed.exit_code if completed else None,
            )
        )


def record_completion(
    events: list[StatusEvent],
    previous: TaskExecution,
    completed: TaskExecution,
    superseded: bool,
    reason: str,
) -> None:
    """Emit the final attempt result before a new attempt can be allocated.

    A system stop is distinct from a natural failure during a version change.
    Only the latter requires a failed-run notification on the instance.

    :param events: Notifications for the current frame.
    :param previous: Execution just before closure.
    :param completed: Immutable terminal attempt.
    :param reason: Optional scheduling policy behind the completion.
    :param superseded: Whether replacement caused the stop.
    :returns: None.
    """
    eid = completed.execution_id
    reason = completed.error or reason or f"Execution {eid} ended in {completed.outcome}."
    record_execution(events, completed, previous.state, reason, superseded)
    if completed.outcome in (TaskState.FAILURE, TaskState.ERROR) and not superseded:
        events.append(
            StatusEvent(
                HookTopic.INSTANCE_FAILED_RUN,
                "run_failed",
                completed.key,
                completed.task_instance_version,
                eid,
                previous.state,
                None,
                reason,
                completed.outcome,
                completed.exit_code,
            )
        )
