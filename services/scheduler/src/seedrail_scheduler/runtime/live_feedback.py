"""Translate cumulative process observations into one deterministic frame."""

from dataclasses import replace

from seedrail_contracts.release_rules import normal_exit
from seedrail_contracts.task_definitions import TaskState
from seedrail_scheduler.domain.execution_records import (
    ExecutionStarted,
    ExecutionSuperseded,
    WorkerUpdate,
)

from .execution_lifecycle import ExecutionLifecycle
from .worker_feedback import record_feedback


def apply_update(runtime: ExecutionLifecycle, event: WorkerUpdate) -> None:
    """Use the observed tree end and preserve evidence across a failed handoff.

    :param runtime: Scheduler processing a committed, authenticated input.
    :param event: Cumulative progress or a durable unaccepted withdrawal.
    :returns: None. Late bindings cannot change the current owner.
    """
    eid = event.execution_id
    old = runtime.executions.get(eid)
    if (
        not old
        or old.outcome
        or (old.worker, old.dispatch_seq) != (event.worker, event.dispatch_seq)
    ):
        return
    task = runtime.tasks[old.key]
    fact = event.report
    if fact is None:
        if old.accepted_at:
            runtime.current_frame.rejected.append(f"Execution {eid} already has a Worker receipt.")
        elif old.key in runtime.switching:
            record_feedback(runtime, ExecutionSuperseded(eid))
        elif old.stop_reason:
            runtime.finish_execution(task, TaskState.CANCELLED)
        else:
            runtime.release_binding(old)
        return
    if old.observation and fact.revision <= old.observation.revision:
        return
    runtime.executions[eid] = replace(old, observation=fact, accepted_at=fact.accepted_at)
    if fact.started_at and not old.started_at:
        record_feedback(runtime, ExecutionStarted(eid, fact.started_at))
    if fact.reason is None:
        return
    outcome = TaskState.ERROR
    if fact.reason == "exit":
        assert fact.exit_code is not None
        outcome = normal_exit(fact.exit_code, task.spec.expected_exit_codes)
    elif fact.reason == "interrupt":
        outcome = TaskState.INTERRUPTED
    elif fact.reason == "cancel":
        outcome = TaskState.CANCELLED
    elif fact.reason == "expired":
        outcome = TaskState.OVERDUE
    runtime.finish_execution(
        task,
        outcome,
        exit_code=fact.exit_code,
        error=(fact.detail or f"Execution {eid} ended with {fact.reason}.")
        if outcome == TaskState.ERROR
        else None,
        superseded=fact.reason == "supersede",
        completed_at=fact.finished_at,
    )
