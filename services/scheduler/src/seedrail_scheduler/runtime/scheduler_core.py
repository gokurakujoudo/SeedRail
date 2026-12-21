"""Advance logical time and allocate work to simulated workers."""

import heapq
from dataclasses import replace
from datetime import datetime

from seedrail_scheduler.dependencies.dependency_evaluation import evaluate_dependencies
from seedrail_scheduler.domain.execution_records import (
    DependencyVerdict,
    DispatchExpired,
    ExecutionAccepted,
    ExecutionFinished,
    ExecutionStarted,
    SchedulerEvent,
    TaskControl,
    TaskInstance,
    WorkerSnapshot,
)
from seedrail_scheduler.domain.frame_events import SchedulerFrame, TaskWakeup
from seedrail_scheduler.domain.task_definitions import (
    TERMINAL_STATES,
    TaskSpec,
    TaskState,
    normalize_instant,
)

from .execution_lifecycle import ExecutionLifecycle
from .operator_controls import apply_control


class StepScheduler(ExecutionLifecycle):
    """Run deterministic scheduling decisions on a caller-controlled clock."""

    def advance_clock(self, at: datetime) -> list[SchedulerFrame]:
        """Process all events up to and including a specific instant.

        :param at: Offset-aware target time.
        :returns: Processed frames in chronological order.
        :raises ValueError: The timestamp lacks an offset or precedes the clock.
        """
        at = normalize_instant(at, "the target scheduler time")
        if self.now and at < self.now:
            raise ValueError(f"Cannot move the clock back to {at}. The current time is {self.now}.")
        frames = []
        while (next_at := self.get_next_time()) is not None and next_at <= at:
            frames.append(self.step_frame())
        self.now = at
        return frames

    def run_timeline(self) -> list[SchedulerFrame]:
        """Jump between events until the timeline has no pending work.

        :returns: Ordered frames, excluding intervals with no activity.
        """
        frames = []
        while self.get_next_time() is not None:
            frames.append(self.step_frame())
        return frames

    def step_frame(self) -> SchedulerFrame:
        """Process the next batch of simultaneous inputs before dispatching work.

        Evaluate affected tasks in topological order until their states settle.
        New reports at this same instant form a subsequent frame.

        :returns: Decisions, dispatches and diagnostics for the current batch.
        :raises StopIteration: No live events remain.
        """
        if self.get_next_time() is None:
            raise StopIteration(f"No events remain at scheduler time {self.now}.")
        at = heapq.heappop(self._times)
        events = [e for e in self._events.pop(at) if self._check_event_liveness(e, at)]
        self.now = at
        frame = self._frame = SchedulerFrame(at, tuple(events))
        try:
            added = self.graph.register_instances(e for e in events if isinstance(e, TaskSpec))
        except ValueError as exc:
            frame.rejected.append(str(exc))
            added = set()
        for key in sorted(added):
            self._activate_task(self.tasks[key])
            self._dirty.update(self.graph.downstream.get(key, ()))

        # A completion takes precedence over a simultaneous timeout.
        for kind in (
            WorkerSnapshot,
            ExecutionAccepted,
            ExecutionStarted,
            ExecutionFinished,
            DispatchExpired,
            TaskControl,
            TaskWakeup,
        ):
            for event in events:
                if isinstance(event, kind):
                    self._apply_event(event)
        while self._dirty:
            batch, self._dirty = self._dirty, set()
            for key in sorted(batch, key=self.graph.rank.__getitem__):
                self._dirty.discard(key)
                self._evaluate_task(self.tasks[key])
        self._dispatch_tasks()
        frame.occupied = {name: len(self._slots[name]) for name in sorted(self.workers)}
        frame.next_at = self.get_next_time()
        return frame

    def _apply_event(self, event: SchedulerEvent | TaskWakeup) -> None:
        """Apply one input after registering all new definitions.

        :param event: Worker snapshot, timer, control or execution report.
        :returns: None. The current frame records any rejected input.
        """
        match event:
            case WorkerSnapshot():
                self.workers[event.name] = event
            case TaskWakeup(key, "timeout", eid):
                task = self.tasks[key]
                if task.active_id == eid:
                    self._finish_execution(
                        task,
                        TaskState.ERROR,
                        error=f"Execution {eid} timed out after {task.spec.timeout}.",
                    )
            case TaskWakeup(key, "deadline") if self.tasks[key].active_id is not None:
                task = self.tasks[key]
                execution = self.executions[task.active_id]
                if not execution.manual_action and task.phase != TaskState.RUNNING:
                    if execution.dispatched_at is None:
                        self._dirty.add(key)
                    else:
                        self._frame.reconcile.append(task.active_id)
            case TaskWakeup(key):
                self._dirty.add(key)
            case TaskControl():
                apply_control(self, event)
            case _:
                self._record_feedback(event)

    def _evaluate_task(self, task: TaskInstance) -> None:
        """Check the start window before evaluating dependency conditions.

        :param task: Task affected by a change in this frame.
        :returns: None. An impossible dependency stays in ``WaitDependency``.
        """
        pending = self.executions.get(task.active_id)
        if task.phase in TERMINAL_STATES or (
            pending and (pending.manual_action or pending.dispatched_at)
        ):
            return
        spec = task.spec
        if spec.deadline and self.now > spec.deadline:
            if pending:
                self._finish_execution(task, TaskState.OVERDUE)
            else:
                self._change_state(
                    task, TaskState.OVERDUE, f"The start deadline of {spec.deadline} has passed."
                )
            return
        earliest = task.retry_at or spec.not_before
        if earliest and self.now < earliest:
            self._change_state(
                task,
                TaskState.WAIT_TIME,
                f"Retry at {earliest}." if task.retry_at else f"Wait until {earliest}.",
            )
            return
        task.retry_at = None
        decision = evaluate_dependencies(spec.depends, self.tasks)
        task.decision = self._frame.evaluations[spec.key] = decision
        if decision.verdict == DependencyVerdict.SATISFIED:
            self._change_state(task, TaskState.READY, decision.verdict)
        else:
            self._change_state(task, TaskState.WAIT_DEPENDENCY, decision.verdict)

    def _dispatch_tasks(self) -> None:
        """Reserve compatible worker slots by descending priority and task key.

        :returns: None. Each reservation binds a worker to exactly one attempt.
        """
        available = [
            name
            for name, w in sorted(self.workers.items())
            if w.online and len(self._slots[name]) < w.capacity
        ]
        if not available:
            return
        for key in sorted(self._ready, key=lambda k: (-self.tasks[k].spec.priority, k)):
            task = self.tasks[key]
            name = next((n for n in available if task.spec.tags <= self.workers[n].tags), None)
            if name is None:
                continue
            pending = self.executions.get(task.active_id) or self.queue_execution(task)
            eid = pending.execution_id
            execution = replace(
                pending,
                worker=name,
                dispatched_at=self.now,
                inputs=() if pending.manual_action else task.decision.evidence,
            )
            self.executions[eid] = execution
            task.has_dispatched = True
            self._ready.remove(key)
            self._slots[name].add(eid)
            self._frame.dispatches.append(execution)
            if len(self._slots[name]) >= self.workers[name].capacity:
                available.remove(name)
                if not available:
                    break
