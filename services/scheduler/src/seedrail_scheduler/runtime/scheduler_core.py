"""Advance logical time and allocate work to simulated workers."""

import heapq
from dataclasses import replace
from datetime import datetime

from seedrail_contracts.cascade_requests import CascadeBatch
from seedrail_contracts.historical_seeds import HistoricalWindow
from seedrail_contracts.seed_batches import SeedBatch
from seedrail_contracts.task_definitions import (
    CLOSED_STATES,
    InstanceKey,
    TaskSpec,
    TaskState,
    normalize_instant,
)
from seedrail_scheduler.dependencies.dependency_evaluation import evaluate_dependencies
from seedrail_scheduler.domain.dispatch_observations import observe_candidates
from seedrail_scheduler.domain.execution_records import (
    DependencyEvidence,
    DependencyVerdict,
    DispatchExpired,
    ExecutionAccepted,
    ExecutionFinished,
    ExecutionStarted,
    ExecutionSuperseded,
    MaintenanceControl,
    SchedulerEvent,
    TaskControl,
    TaskInstance,
    WorkerSnapshot,
    WorkerUpdate,
)
from seedrail_scheduler.domain.frame_events import SchedulerFrame, TaskWakeup
from seedrail_scheduler.domain.status_events import HookTopic

from .live_feedback import apply_update
from .manual_runs import get_priority
from .operator_controls import apply_control
from .version_switch import VersionRequest, VersionScheduler
from .worker_feedback import record_feedback


class StepScheduler(VersionScheduler):
    """Run deterministic scheduling decisions on a caller-controlled clock."""

    def __init__(self) -> None:
        """Initialize dispatch policy before processing any replayed control.

        :returns: None.
        """
        super().__init__()
        self.maintenance = MaintenanceControl()

    def advance_clock(self, at: datetime) -> list[SchedulerFrame]:
        """Process all events up to and including a specific instant.

        :param at: Offset-aware target time.
        :returns: Processed frames in chronological order.
        :raises ValueError: The timestamp lacks an offset or precedes the clock.
        """
        at = normalize_instant(at, "the target scheduler time")
        if self.now and at < self.now:
            raise ValueError(f"Cannot move the clock back to {at}. The current time is {self.now}.")
        frames: list[SchedulerFrame] = []
        while (next_at := self.get_next_time()) is not None and next_at <= at:
            frames.append(self.step_frame())
        self.now = at
        return frames

    def run_timeline(self) -> list[SchedulerFrame]:
        """Jump between events until the timeline has no pending work.

        :returns: Ordered frames, excluding intervals with no activity.
        """
        frames: list[SchedulerFrame] = []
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
        self._timers.pop(at, None)
        events = [e for e in self._events.pop(at) if self._check_event_liveness(e, at)]
        self.now = at
        frame = self.current_frame = SchedulerFrame(at, tuple(events))
        direct = tuple(e for e in events if isinstance(e, TaskSpec))
        if direct:
            self._waiting.append(VersionRequest(direct, None))
        self._waiting.extend(VersionRequest(e.tasks, e) for e in events if isinstance(e, SeedBatch))
        self._waiting.extend(
            VersionRequest(tuple(t for d in e.days for t in d.tasks), e.days[0], e.days)
            for e in events
            if isinstance(e, HistoricalWindow)
        )
        self.process_requests()

        # A completion takes precedence over a simultaneous timeout.
        for kind in (
            MaintenanceControl,
            WorkerSnapshot,
            WorkerUpdate,
            ExecutionAccepted,
            ExecutionStarted,
            ExecutionFinished,
            DispatchExpired,
            ExecutionSuperseded,
            CascadeBatch,
            TaskControl,
            TaskWakeup,
        ):
            if kind is CascadeBatch:
                self.complete_requests()
            if kind is TaskControl:
                self.complete_recoveries()
                # A released recovery can be the final live event for a queued import.
                self.process_requests()
            for event in events:
                if isinstance(event, kind):
                    self._apply_event(event)
        while self._dirty:
            batch, self._dirty = self._dirty, set()
            for key in sorted(batch, key=self.graph.rank.__getitem__):
                self._dirty.discard(key)
                self._evaluate_task(self.tasks[key])
        if not self.maintenance.paused:
            self._dispatch_tasks()
        # Do not ask the host to stop an attempt that finished in this frame.
        frame.stop_requests = [
            eid for eid in frame.stop_requests if self.executions[eid].outcome is None
        ]
        frame.occupied = {name: len(self._slots[name]) for name in sorted(self.workers)}
        frame.next_at = self.get_next_time()
        # Replay rebuilds this index from the same logical transitions. A worker
        # acknowledgement or a failed run alone cannot change the displayed time.
        for notice in frame.notifications:
            if notice.topic in (HookTopic.INSTANCE_CREATED, HookTopic.INSTANCE_CHANGED):
                self.state_changed_at[notice.key, notice.task_instance_version] = frame.at
        return frame

    def _apply_event(self, event: SchedulerEvent | TaskWakeup) -> None:
        """Apply one input after registering all new definitions.

        :param event: Worker snapshot, timer, control or execution report.
        :returns: None. The current frame records any rejected input.
        """
        if isinstance(event, TaskWakeup) and (
            event.key in self.switching
            or event.task_instance_version != self.tasks[event.key].task_instance_version
        ):
            return
        match event:
            case MaintenanceControl():
                self.current_frame.maintenance = self.maintenance = event
            case WorkerUpdate():
                apply_update(self, event)
            case WorkerSnapshot():
                self.workers[event.name] = event
            case TaskWakeup(key, "timeout", eid):
                task = self.tasks[key]
                if task.active_id == eid:
                    assert eid is not None
                    owner = self.executions[eid].worker
                    if owner and self.workers[owner].managed:
                        self.current_frame.reconcile.append(eid)
                        return
                    self.finish_execution(
                        task,
                        TaskState.ERROR,
                        error=f"Execution {eid} timed out after {task.spec.timeout}.",
                    )
            case TaskWakeup(key, "deadline") if self.tasks[key].active_id is not None:
                task = self.tasks[key]
                assert task.active_id is not None
                execution = self.executions[task.active_id]
                if not execution.manual_action and task.phase != TaskState.RUNNING:
                    if execution.dispatched_at is None:
                        self._dirty.add(key)
                    else:
                        self.current_frame.reconcile.append(task.active_id)
            case TaskWakeup(key):
                self._dirty.add(key)
            case CascadeBatch():
                self.reserve_recovery(event)
            case TaskControl():
                frame = self.current_frame
                start = len(frame.rejected)
                apply_control(self, event)
                frame.control_errors.append(" ".join(frame.rejected[start:]))
            case _:
                # Registration consumed every TaskSpec before this event pass.
                assert not isinstance(event, (TaskSpec, SeedBatch, HistoricalWindow))
                record_feedback(self, event)

    def _evaluate_task(self, task: TaskInstance) -> None:
        """Check the start window before evaluating dependency conditions.

        :param task: Task affected by a change in this frame.
        :returns: None. An impossible dependency stays in ``WaitDependency``.
        """
        if (
            task.spec.key in self.switching
            or task.phase in CLOSED_STATES
            or task.phase == TaskState.PAUSED
        ):
            return
        assert task.active_id is not None
        pending = self.executions[task.active_id]
        if pending.manual_action or pending.dispatched_at:
            return
        spec = task.spec
        deadline = pending.deadline_override or spec.deadline
        if deadline and self.current_frame.at > deadline:
            self.finish_execution(task, TaskState.OVERDUE)
            return
        if pending.dispatch_seq:
            self._ready.add(task.spec.key)
            return
        earliest = task.retry_at or spec.not_before
        if earliest and self.current_frame.at < earliest:
            self.change_state(
                task,
                TaskState.WAIT_TIME,
                f"Retry at {earliest}." if task.retry_at else f"Wait until {earliest}.",
            )
            return
        task.retry_at = None
        decision = evaluate_dependencies(spec.depends, self.tasks, self.switching)
        task.decision = self.current_frame.evaluations[spec.key] = decision
        if decision.verdict == DependencyVerdict.SATISFIED:
            self.change_state(task, TaskState.READY, decision.verdict)
        else:
            self.change_state(task, TaskState.WAIT_DEPENDENCY, decision.verdict)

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

        def dispatch_order(k: InstanceKey) -> tuple[int, InstanceKey]:
            """Put the highest effective attempt priority first, breaking ties by key.

            :param k: Ready instance key.
            :returns: Deterministic placement for the next available slot.
            """
            return -get_priority(self, self.tasks[k]), k

        for key in sorted(self._ready, key=dispatch_order):
            task = self.tasks[key]
            name = next((n for n in available if task.spec.tags <= self.workers[n].tags), None)
            if name is None:
                continue
            assert task.active_id is not None
            pending = self.executions[task.active_id]
            eid = pending.execution_id
            if not pending.dispatch_seq:
                self.current_frame.observations[eid] = observe_candidates(
                    task, self.tasks, self.switching
                )
            inputs: tuple[DependencyEvidence, ...] = ()
            if pending.dispatch_seq:
                inputs = pending.inputs
            elif not pending.manual_action:
                assert task.decision is not None
                inputs = task.decision.evidence
            execution = replace(
                pending,
                worker=name,
                dispatch_seq=pending.dispatch_seq + 1,
                dispatched_at=self.current_frame.at,
                inputs=inputs,
            )
            self.executions[eid] = execution
            self._ready.remove(key)
            self._slots[name].add(eid)
            self.current_frame.dispatches.append(execution)
            if len(self._slots[name]) >= self.workers[name].capacity:
                available.remove(name)
                if not available:
                    break
