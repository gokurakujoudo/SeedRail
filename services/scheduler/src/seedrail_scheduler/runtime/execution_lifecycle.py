"""Manage pending events, worker reports and operator controls."""

import heapq
from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timedelta

from seedrail_scheduler.dependencies.instance_graph import InstanceGraph
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    DispatchExpired,
    ExecutionAccepted,
    ExecutionFinished,
    ExecutionStarted,
    SchedulerEvent,
    TaskExecution,
    TaskInstance,
    WorkerSnapshot,
)
from seedrail_scheduler.domain.frame_events import SchedulerFrame, StateChange, TaskWakeup
from seedrail_scheduler.domain.task_definitions import (
    TERMINAL_STATES,
    InstanceKey,
    TaskState,
    normalize_instant,
)


class ExecutionLifecycle:
    """Track execution history, task transitions and worker reservations."""

    def __init__(self):
        """Create an empty runtime with no scheduled work or reserved capacity.

        :returns: None.
        """
        self.graph = InstanceGraph()
        self.tasks = self.graph.tasks
        self.executions: dict[int, TaskExecution] = {}
        self.workers: dict[str, WorkerSnapshot] = {}
        self._slots: dict[str, set[int]] = defaultdict(set)
        self._ready: set[InstanceKey] = set()
        self._dirty: set[InstanceKey] = set()
        self._times: list[datetime] = []
        self._events: dict[datetime, list[SchedulerEvent | TaskWakeup]] = {}
        self.now: datetime | None = None
        self._frame: SchedulerFrame

    def post_events(self, at: datetime, *events: SchedulerEvent) -> None:
        """Group pending events by delivery time.

        :param at: Offset-aware delivery time at or after the current clock.
        :param events: Task definitions, worker updates, reports or controls.
        :returns: None.
        :raises ValueError: The timestamp lacks an offset or precedes the clock.
        """
        at = normalize_instant(at, "the event delivery time")
        if self.now and at < self.now:
            raise ValueError(
                f"Cannot post events at {at}. The scheduler has already reached {self.now}."
            )
        for event in events:
            self._queue_event(at, event)

    def _queue_event(self, at: datetime, event: SchedulerEvent | TaskWakeup) -> None:
        """Append an event without duplicating its entry in the time heap.

        :param at: Normalized UTC event time.
        :param event: External input or internal timer.
        :returns: None.
        """
        if at not in self._events:
            self._events[at] = []
            heapq.heappush(self._times, at)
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
        if task.phase in TERMINAL_STATES or task.phase == TaskState.RUNNING:
            return event.reason == "timeout" and task.active_id == event.execution_id
        if task.active_id is not None and self.executions[task.active_id].manual_action:
            return False
        if event.reason == "retry_at":
            return task.retry_at == at
        if event.reason == "timeout":
            return False
        return event.attempt == max(1, len(task.attempts))

    def get_next_time(self) -> datetime | None:
        """Find the earliest pending work and discard obsolete timer buckets.

        :returns: Next UTC timestamp, or no value when no events remain.
        """
        # Discard stale timers before advancing the clock.
        while self._times:
            at = self._times[0]
            if any(self._check_event_liveness(e, at) for e in self._events[at]):
                return at
            heapq.heappop(self._times)
            del self._events[at]
        return None

    def _activate_task(self, task: TaskInstance) -> None:
        """Schedule the time window for an initial attempt or an automatic retry.

        :param task: Registered task whose time window should be checked.
        :returns: None.
        """
        spec = task.spec
        self._dirty.add(spec.key)
        if not task.retry_at and spec.not_before and spec.not_before > self.now:
            self._queue_event(spec.not_before, TaskWakeup(spec.key, "not_before"))
        # Wake just after the inclusive deadline.
        if (
            spec.deadline
            and spec.deadline >= self.now
            and spec.deadline.replace(tzinfo=None) < datetime.max
        ):
            self._queue_event(
                spec.deadline + timedelta.resolution,
                TaskWakeup(spec.key, "deadline", attempt=max(1, len(task.attempts))),
            )

    def _change_state(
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
        if before != task.state:
            if task.state != phase:
                reason = (
                    f"The latest outcome was {phase}. The best result remains {task.state} "
                    f"for {key}."
                )
            self._frame.changes.append(StateChange(key, before, task.state, reason))
        if phase == TaskState.READY:
            self._ready.add(key)
        else:
            self._ready.discard(key)
        if before in TERMINAL_STATES or task.state in TERMINAL_STATES:
            self._dirty.update(self.graph.downstream.get(key, ()))

    def queue_execution(
        self, task: TaskInstance, action: ControlAction | None = None
    ) -> TaskExecution:
        """Allocate one execution ID before the attempt needs a worker.

        :param task: Instance with no queued or running execution.
        :param action: Manual scheduling override for this attempt only.
        :returns: New pending execution without a worker reservation.
        :raises ValueError: The instance already has an open execution.
        """
        if task.active_id is not None:
            raise ValueError(
                f"Cannot queue {task.spec.key}. Stop execution {task.active_id} first."
            )
        eid = len(self.executions) + 1
        execution = TaskExecution(
            eid, task.spec.key, len(task.attempts) + 1, queued_at=self.now, manual_action=action
        )
        self.executions[eid] = execution
        task.attempts.append(eid)
        task.active_id = eid
        return execution

    def _record_feedback(
        self, event: ExecutionAccepted | ExecutionStarted | ExecutionFinished | DispatchExpired
    ) -> None:
        """Update the active attempt, ignoring repeated and superseded reports.

        :param event: Worker report for an execution ID.
        :returns: None. Inconsistent reports appear in the frame diagnostics.
        """
        eid = event.execution_id
        execution = self.executions.get(eid)
        if execution is None:
            self._frame.rejected.append(
                f"Cannot apply {type(event).__name__}. Execution {eid} is unknown."
            )
            return
        task = self.tasks[execution.key]
        if task.active_id != eid:
            return  # Ignore duplicate reports for a closed attempt.
        if execution.dispatched_at is None:
            self._frame.rejected.append(
                f"Cannot apply {type(event).__name__} to execution {eid} before dispatch."
            )
            return
        deadline = None if execution.manual_action else task.spec.deadline
        if isinstance(event, ExecutionAccepted):
            if not execution.accepted_at and not execution.started_at:
                self.executions[eid] = replace(execution, accepted_at=self.now)
        elif isinstance(event, ExecutionStarted):
            if execution.started_at:
                return
            start = event.actual_start or self.now
            if not execution.dispatched_at <= start <= self.now:
                self._frame.rejected.append(
                    f"Execution {eid} reported a start at {start}. Expected a time between {execution.dispatched_at} and {self.now}."
                )
                return
            self.executions[eid] = replace(execution, started_at=start)
            if deadline and start > deadline:
                self._frame.reconcile.append(eid)
                self._frame.warnings.append(
                    f"Execution {eid} started at {start}, after its deadline of {deadline}. Check the worker clock."
                )
            self._change_state(task, TaskState.RUNNING, f"Execution {eid} started at {start}.")
            if task.spec.timeout:
                end = start + task.spec.timeout
                self._queue_event(max(self.now, end), TaskWakeup(task.spec.key, "timeout", eid))
        elif isinstance(event, DispatchExpired):
            if execution.started_at or not deadline or self.now <= deadline:
                self._frame.rejected.append(
                    f"Cannot expire execution {eid} at {self.now}. Deadline={deadline}, started_at={execution.started_at}."
                )
                return
            self._finish_execution(task, TaskState.OVERDUE)
        elif event.error is not None:
            self._finish_execution(task, TaskState.ERROR, error=event.error)
        elif not execution.started_at:
            self._frame.rejected.append(
                f"Cannot record exit code {event.exit_code} for execution {eid} before the worker confirms a start."
            )
        else:
            outcome = TaskState.SUCCESS if event.exit_code == 0 else TaskState.FAILURE
            self._finish_execution(task, outcome, exit_code=event.exit_code)

    def _finish_execution(
        self,
        task: TaskInstance,
        outcome: TaskState,
        *,
        exit_code: int | None = None,
        error: str | None = None,
    ) -> None:
        """Close an attempt, release its slot and retry eligible failures.

        :param task: Task with an active execution.
        :param outcome: Final state for this attempt.
        :param exit_code: Process exit status, when available.
        :param error: Execution error, when available.
        :returns: None. Each closed execution contributes to the aggregate result.
        """
        eid = task.active_id
        execution = self.executions[eid]
        completed = self.executions[eid] = replace(
            execution, finished_at=self.now, outcome=outcome, exit_code=exit_code, error=error
        )
        self._frame.completed.append(completed)
        if execution.worker is not None:
            self._slots[execution.worker].remove(eid)
        task.retry_at = None
        task.active_id = None
        spec = task.spec
        if outcome in (TaskState.FAILURE, TaskState.ERROR) and task.retries_used < spec.retries:
            self.queue_execution(task)
            task.retries_used += 1
            task.retry_at = max(self.now + spec.retry_delay, spec.not_before or self.now)
            self._change_state(
                task,
                TaskState.WAIT_TIME,
                f"Execution {eid} ended in {outcome}. Retry at {task.retry_at}.",
                completed,
            )
            if task.retry_at > self.now:
                self._queue_event(task.retry_at, TaskWakeup(spec.key, "retry_at"))
            self._activate_task(task)
            return
        self._change_state(task, outcome, error or outcome.value, completed)
