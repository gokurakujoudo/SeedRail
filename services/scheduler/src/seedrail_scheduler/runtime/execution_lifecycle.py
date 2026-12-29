"""Manage pending events, worker reports and operator controls."""

import heapq
from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timedelta

from seedrail_contracts.task_definitions import (
    CLOSED_STATES,
    InstanceKey,
    TaskState,
    normalize_instant,
)
from seedrail_scheduler.dependencies.instance_graph import InstanceGraph
from seedrail_scheduler.domain.execution_records import (
    SchedulerEvent,
    TaskExecution,
    TaskInstance,
    WorkerSnapshot,
)
from seedrail_scheduler.domain.frame_events import SchedulerFrame, StateChange, TaskWakeup
from seedrail_scheduler.domain.status_events import (
    record_completion,
    record_execution,
    record_instance,
    resolve_completion,
)


class ExecutionLifecycle:
    """Track execution history, task transitions and worker reservations."""

    def __init__(self) -> None:
        """Create an empty runtime with no scheduled work or reserved capacity.

        :returns: None.
        """
        self.graph = InstanceGraph()
        self.tasks = self.graph.tasks
        self.executions: dict[int, TaskExecution] = {}
        self.priority_overrides: dict[int, int] = {}
        self.retry_successors: dict[int, int] = {}
        self.state_changed_at: dict[tuple[InstanceKey, int], datetime] = {}
        self.workers: dict[str, WorkerSnapshot] = {}
        self._slots: dict[str, set[int]] = defaultdict(set)
        self._ready: set[InstanceKey] = set()
        self.switching: frozenset[InstanceKey] = frozenset()
        self._dirty: set[InstanceKey] = set()
        self._times: list[datetime] = []
        self._events: dict[datetime, list[SchedulerEvent | TaskWakeup]] = {}
        self._timers: dict[datetime, set[TaskWakeup]] = defaultdict(set)
        self.now: datetime | None = None
        self.current_frame: SchedulerFrame

    def post_events(self, at: datetime, *events: SchedulerEvent) -> None:
        """Group pending events by delivery time.

        :param at: Offset-aware delivery time at or after the current clock.
        :param events: Task definitions, worker updates, reports or controls.
        :returns: None.
        :raises ValueError: The timestamp lacks an offset or precedes the clock.
        """
        at = normalize_instant(at, "the event delivery time")
        if self.now and at < self.now:
            raise ValueError(f"Cannot post at {at}. The scheduler has already reached {self.now}.")
        for event in events:
            self.queue_event(at, event)

    def queue_event(self, at: datetime, event: SchedulerEvent | TaskWakeup) -> None:
        """Append an event without duplicating its entry in the time heap.

        :param at: Normalized UTC event time.
        :param event: External input or internal timer.
        :returns: None.
        """
        if at not in self._events:
            self._events[at] = []
            heapq.heappush(self._times, at)
        if isinstance(event, TaskWakeup):
            # A resume may restore a timer still queued behind another live frame.
            if event in self._timers[at]:
                return
            self._timers[at].add(event)
        self._events[at].append(event)

    def _check_event_liveness(self, event: SchedulerEvent | TaskWakeup, at: datetime) -> bool:
        """Check whether a queued timer still applies to its task or attempt.

        :param event: Candidate input or wakeup.
        :param at: Scheduled delivery time.
        :returns: True for external inputs and live timers.
        """
        if not isinstance(event, TaskWakeup):
            return True
        task = self.tasks[event.key]
        if (
            event.key in self.switching
            or task.task_instance_version != event.task_instance_version
            or task.phase == TaskState.PAUSED
        ):
            return False
        if task.phase in CLOSED_STATES or task.phase == TaskState.RUNNING:
            return event.reason == "timeout" and task.active_id == event.execution_id
        assert task.active_id is not None
        attempt = self.executions[task.active_id]
        if attempt.manual_action or task.active_id != event.execution_id:
            return False
        if event.reason == "retry_at":
            return task.retry_at == at
        if event.reason == "deadline":
            return (attempt.deadline_override or task.spec.deadline) == at - timedelta.resolution
        return event.reason == "not_before"

    def get_next_time(self) -> datetime | None:
        """Find the earliest pending work and discard obsolete timer buckets.

        :returns: Next UTC timestamp, or no value when no events remain.
        """
        while self._times:
            at = self._times[0]
            if any(self._check_event_liveness(e, at) for e in self._events[at]):
                return at
            heapq.heappop(self._times)
            del self._events[at]
            self._timers.pop(at, None)
        return None

    def activate_task(self, task: TaskInstance) -> None:
        """Schedule the original window for a new, resumed or retried attempt.

        :param task: Registered task whose time window should be checked.
        :returns: None.
        """
        spec = task.spec
        if task.phase == TaskState.PAUSED:
            return
        self._dirty.add(spec.key)
        earliest = task.retry_at or spec.not_before
        if earliest and earliest > self.current_frame.at:
            reason = "retry_at" if task.retry_at else "not_before"
            wake = TaskWakeup(spec.key, reason, task.active_id, task.task_instance_version)
            self.queue_event(earliest, wake)
        assert task.active_id is not None
        deadline = self.executions[task.active_id].deadline_override or spec.deadline
        now = self.current_frame.at
        if deadline and now <= deadline < datetime.max.replace(tzinfo=now.tzinfo):
            wake = TaskWakeup(spec.key, "deadline", task.active_id, task.task_instance_version)
            self.queue_event(deadline + timedelta.resolution, wake)

    def change_state(
        self,
        task: TaskInstance,
        phase: TaskState,
        reason: str,
        completed: TaskExecution | None = None,
    ) -> None:
        """Update scheduling progress and notify downstream tasks of changed evidence.

        :param task: Instance to update.
        :param phase: New scheduling phase of the current attempt.
        :param reason: Explanation for the frame history.
        :param completed: Newly closed execution, including a failure before a retry.
        :returns: None.
        """
        key = task.spec.key
        before = task.state
        task.update_phase(phase, completed)
        if (eid := task.active_id) is not None:
            previous = self.executions[eid]
            self.executions[eid] = replace(previous, state=phase)
            record_execution(
                self.current_frame.notifications, self.executions[eid], previous.state, reason
            )
        if before != task.state:
            self.current_frame.changes.append(StateChange(key, before, task.state, reason))
        record_instance(self.current_frame.notifications, task, before, reason, completed)
        if phase == TaskState.READY:
            self._ready.add(key)
        else:
            self._ready.discard(key)
        if (
            before in CLOSED_STATES
            or task.state in CLOSED_STATES
            or (before == TaskState.INITIALIZED and task.registered_priority is not None)
        ):
            self._dirty.update(self.graph.downstream.get(key, ()))

    def queue_execution(self, task: TaskInstance) -> TaskExecution:
        """Allocate one execution ID before the attempt needs a worker.

        :param task: Instance with no queued or running execution.
        :returns: New pending execution without a worker reservation.
        :raises ValueError: The instance already has an open execution.
        """
        if task.active_id is not None:
            raise ValueError(
                f"Cannot queue {task.spec.key}. Stop execution {task.active_id} first."
            )
        eid = len(self.executions) + 1
        execution = TaskExecution(
            eid,
            task.spec.key,
            len(task.attempts) + 1,
            task_instance_version=task.task_instance_version,
            queued_at=self.current_frame.at,
            state=TaskState.INITIALIZED if task.attempts else task.phase,
        )
        record_execution(
            self.current_frame.notifications, execution, None, f"Queued execution {eid}."
        )
        self.executions[eid] = execution
        task.attempts.append(eid)
        task.active_id = eid
        return execution

    def release_binding(self, execution: TaskExecution) -> None:
        """Requeue a verified unaccepted attempt without invalidating its inputs.

        :param execution: Attempt whose previous dispatch can never start.
        :returns: None.
        """
        assert execution.worker
        self._slots[execution.worker].remove(execution.execution_id)
        self.executions[execution.execution_id] = replace(
            execution, worker=None, dispatched_at=None
        )
        self._ready.add(execution.key)
        self._dirty.add(execution.key)

    def finish_execution(
        self,
        task: TaskInstance,
        outcome: TaskState,
        *,
        exit_code: int | None = None,
        error: str | None = None,
        reason: str = "",
        superseded: bool = False,
        completed_at: datetime | None = None,
    ) -> None:
        """Close an attempt, release its slot and retry eligible failures.

        :param task: Task with an active execution.
        :param outcome: Final state for this attempt.
        :param exit_code: Process exit status, when available.
        :param error: Execution error, when available.
        :param reason: Explanation of a policy decision such as a calendar skip.
        :param completed_at: Confirmed tree end, independent of report delivery.
        :param superseded: The scheduler stopped this attempt for a revision.
        :returns: None. Any new retry immediately becomes the current execution.
        """
        eid = task.active_id
        assert eid is not None
        execution = self.executions[eid]
        outcome, reason = resolve_completion(
            task, outcome, exit_code, superseded and task.spec.key in self.switching, reason
        )
        completed = self.executions[eid] = replace(
            execution,
            finished_at=completed_at or self.current_frame.at,
            outcome=outcome,
            state=outcome,
            exit_code=exit_code,
            error=error,
        )
        self.current_frame.completed.append(completed)
        record_completion(
            self.current_frame.notifications, execution, completed, superseded, reason
        )
        if execution.worker is not None:
            self._slots[execution.worker].remove(eid)
        task.retry_at = None
        task.active_id = None
        spec = task.spec
        if (
            not superseded
            and not execution.forced_rerun
            and spec.key not in self.switching
            and outcome in (TaskState.FAILURE, TaskState.ERROR)
            and task.retries_used < spec.retries
        ):
            retry = self.queue_execution(task)
            self.retry_successors[eid] = retry.execution_id
            if eid in self.priority_overrides:
                self.priority_overrides[retry.execution_id] = self.priority_overrides[eid]
            if execution.share_deadline:
                self.executions[retry.execution_id] = replace(
                    retry, share_deadline=True, deadline_override=task.retry_deadline
                )
            task.retries_used += 1
            task.retry_at = max(
                (completed_at or self.current_frame.at) + spec.retry_delay,
                spec.not_before or self.current_frame.at,
            )
            message = f"Execution {eid} ended in {outcome}. Retry at {task.retry_at}."
            self.change_state(task, TaskState.WAIT_TIME, message, completed)
            self.activate_task(task)
        else:
            self.change_state(task, outcome, error or reason or outcome.value, completed)
