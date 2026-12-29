"""Hold one selection until every running process tree has really stopped."""

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal

from seedrail_contracts.cascade_requests import CascadeBatch, RecoveryItem
from seedrail_contracts.task_definitions import InstanceKey, TaskState

from .execution_lifecycle import ExecutionLifecycle


@dataclass
class RecoveryRecord:
    """Follow the original execution IDs through a confirmed repair.

    :param command: Immutable selection, including the operator identity.
    :param at: Initial confirmation time.
    :param status: Waiting for proof, applied together, or stale.
    :param results: Actual execution IDs, in the submitted order.
    """

    command: CascadeBatch
    at: datetime
    status: Literal["waiting", "refresh", "applied"] = "waiting"
    results: tuple[int, ...] = ()


class RecoveryScheduler(ExecutionLifecycle):
    """Reserve only affected tasks and publish each accepted repair in one frame."""

    def __init__(self) -> None:
        """Start with empty receipt and pending indexes.

        :returns: None.
        """
        super().__init__()
        self.cascades: dict[tuple[str, str], RecoveryRecord] = {}
        self._repairs: dict[tuple[str, str], frozenset[InstanceKey]] = {}

    def reserve_recovery(self, command: CascadeBatch) -> None:
        """Recheck the frozen selection after simultaneous Worker events.

        :param command: Validated batch from the journal.
        :returns: None. A changed selection needs a new confirmation.
        """
        identity = command.principal, command.request_id
        if identity in self.cascades:
            return
        record = self.cascades[identity] = RecoveryRecord(command, self.current_frame.at)
        pairs = [(row, self.executions[row.execution_id]) for row in command.items]
        keys = frozenset(attempt.key for _, attempt in pairs)
        if keys & self.switching or any(
            self.tasks[attempt.key].attempts[-1] != row.execution_id or attempt.state != row.state
            for row, attempt in pairs
        ):
            record.status = "refresh"
            return
        self._repairs[identity] = keys
        self.switching = self.switching.union(keys)
        for row, attempt in pairs:
            self._ready.discard(attempt.key)
            self._dirty.update(self.graph.downstream.get(attempt.key, ()))
            if row.state == TaskState.RUNNING:
                self.executions[row.execution_id] = replace(attempt, stop_reason="interrupt")
                self.current_frame.stop_requests.append(row.execution_id)

    def complete_recoveries(self) -> None:
        """Publish all successors together or retain the real outcomes for review.

        :returns: None. Unknown Worker results keep their original reservations.
        """
        for identity, keys in tuple(self._repairs.items()):
            record = self.cascades[identity]
            rows = record.command.items
            stopped = [
                self.executions[r.execution_id].outcome
                for r in rows
                if r.state == TaskState.RUNNING
            ]
            if None in stopped:
                continue
            del self._repairs[identity]
            self.switching = self.switching.difference(keys)
            for key in sorted(keys):
                self._dirty.update(self.graph.downstream.get(key, ()))
            if any(value != TaskState.INTERRUPTED for value in stopped) or any(
                r.deadline and not r.paused and r.deadline < self.current_frame.at for r in rows
            ):
                record.status = "refresh"
                for key in sorted(keys):
                    task = self.tasks[key]
                    if task.active_id is not None:
                        self.activate_task(task)
                        if task.state == TaskState.READY:
                            self._ready.add(key)
                continue
            record.results = tuple(self._prepare_attempt(row) for row in rows)
            record.status = "applied"

    def _prepare_attempt(self, row: RecoveryItem) -> int:
        """Retain pending attempts and put fresh executions through normal checks.

        :param row: Confirmed choices for one unchanged task.
        :returns: Original or newly allocated execution ID.
        """
        previous = self.executions[row.execution_id]
        task = self.tasks[previous.key]
        fresh = task.active_id is None
        if fresh:
            task.retries_used = 0
            task.retry_at = None
            task.retry_deadline = row.deadline
            previous = self.queue_execution(task)
        eid = previous.execution_id
        if row.priority is not None:
            self.priority_overrides[eid] = row.priority
        task.manual_revision += 1
        self.executions[eid] = replace(
            previous,
            deadline_override=row.deadline,
            share_deadline=fresh or previous.share_deadline,
            manual_action=None if row.paused else previous.manual_action,
        )
        self.current_frame.recovered.append(eid)
        if row.paused or fresh or task.state == TaskState.PAUSED:
            task.decision = None
            self.change_state(
                task,
                TaskState.PAUSED if row.paused else TaskState.WAIT_TIME,
                f"Operator selected execution {eid} for cascade recovery.",
            )
        if task.state == TaskState.READY:
            self._ready.add(previous.key)
        self.activate_task(task)
        return eid
