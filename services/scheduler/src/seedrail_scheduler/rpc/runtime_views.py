"""Build read-only runtime snapshots without evaluating a scheduling frame."""

from datetime import UTC, datetime
from typing import cast

from seedrail_contracts.control_actions import ControlAction
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.task_definitions import SUCCESS_GROUP, TaskState
from seedrail_scheduler.domain.execution_records import DependencyEvidence, TaskInstance
from seedrail_scheduler.runtime.manual_runs import get_priority, remaining_retries

from .worker_sessions import WorkerSessions


def list_actions(task: TaskInstance, dispatched: bool, switching: bool) -> list[ControlAction]:
    """Describe legal transitions before the caller's permissions are applied.

    :param task: Current definition.
    :param dispatched: Whether this attempt has ever been dispatched, including a withdrawn booking.
    :param switching: Whether a replacement is pending.
    :returns: Candidate actions. The engine validates every actual request again.
    """
    if switching:
        return []
    if task.active_id is None:
        return [
            ControlAction.FORCE_RERUN,
            ControlAction.ABOLISH if task.state in SUCCESS_GROUP else ControlAction.MARK_AS_SUCCESS,
        ]
    choices = [ControlAction.CANCEL]
    if task.state == TaskState.RUNNING:
        choices.append(ControlAction.INTERRUPT)
    if not dispatched:
        choices.append(ControlAction.SKIP)
    if task.state in (TaskState.INITIALIZED, TaskState.WAIT_TIME, TaskState.WAIT_DEPENDENCY):
        choices.append(ControlAction.PAUSE)
    if task.state == TaskState.PAUSED:
        choices.append(ControlAction.RESUME)
    if task.state in (TaskState.PAUSED, TaskState.WAIT_TIME, TaskState.WAIT_DEPENDENCY):
        choices.append(ControlAction.MARK_AS_READY)
    return choices


class RuntimeViews:
    """Read current engine facts and the original evidence of each attempt."""

    def __init__(self, driver: WorkerSessions, names: list[str]) -> None:
        """Keep a live reference to the sole writer.

        :param driver: Owner of heartbeat state.
        :param names: Configured Worker identities.
        :returns: None.
        """
        self.driver = driver
        self.engine = driver.engine
        self.names = names

    def stamp_view(self, **values: object) -> dict[str, object]:
        """Label an observation without advancing the clock.

        :param values: Public projection.
        :returns: Snapshot tied to one database and revision.
        """
        return dict(
            source=self.engine.source,
            revision=self.engine.read_revision(),
            observed_at=datetime.now(UTC),
            **values,
        )

    def read_worker(self, name: str) -> dict[str, object]:
        """Distinguish connectivity from admission and occupied capacity.

        :param name: Configured Worker.
        :returns: Sanitized health and effective capacity.
        """
        link = self.driver.links.get(name)
        snapshot = self.engine.workers.get(name)
        health = link.pulse.health if link else self.driver.last_health.get(name)
        reserved = len(self.engine.list_bindings(name)) if snapshot else 0
        available = (
            max(0, snapshot.capacity - reserved) if snapshot and snapshot.online and link else 0
        )
        if not link or not health:
            reason = "offline"
        elif health.reason:
            reason = "storage_blocked"
        elif health.available == 0 or reserved >= health.capacity:
            reason = "full"
        elif not available:
            reason = "reconciling"
        else:
            reason = "available"
        return dict(
            name=name,
            connected=bool(link),
            reason=reason,
            available=available,
            reserved=reserved,
            tags=sorted(snapshot.tags) if snapshot else [],
            capacity=health.capacity if health else None,
            occupied=health.occupied if health else None,
            heartbeat=health.observed_at if health else None,
            blocked_at=health.blocked_at if health else None,
            blocked_reason=health.reason if health else None,
        )

    def describe_input(self, fact: DependencyEvidence) -> dict[str, object]:
        """Resolve a recorded input against its original execution.

        :param fact: Authorized dependency observation at dispatch time.
        :returns: The observation with its version-local execution number, if present.
        """
        return dict(
            key=fact.key,
            state=fact.state,
            required=fact.required,
            correction_count=fact.correction_count,
            task_instance_version=fact.task_instance_version,
            execution_id=fact.execution_id,
            execution_number=self.engine.executions[fact.execution_id].attempt
            if fact.execution_id
            else None,
        )

    def read_execution(self, eid: int) -> dict[str, object]:
        """Show immutable dispatch evidence without command arguments or environment.

        :param eid: Attempt number.
        :returns: Attempt facts including the previous bindings.
        :raises ProtocolError: Execution is unknown.
        """
        item = self.engine.executions.get(eid)
        if item is None:
            raise ProtocolError("unknown_execution", 404)
        report = item.observation
        history = [
            dict(dispatch_seq=row[0], worker=row[1])
            for row in self.engine.operations.db.execute(
                "SELECT seq,worker FROM assignments WHERE eid=? ORDER BY seq", (eid,)
            )
        ]
        return dict(
            execution_id=eid,
            key=item.key,
            state=item.state,
            outcome=item.outcome,
            corrections=item.corrections,
            instance_state=self.engine.tasks[item.key].state,
            version=item.task_instance_version,
            attempt=item.attempt,
            execution_number=item.attempt,
            worker=item.worker,
            assignments=history,
            inputs=item.inputs,
            dispatched_at=item.dispatched_at,
            accepted_at=item.accepted_at,
            started_at=item.started_at,
            finished_at=item.finished_at,
            exit_code=item.exit_code,
            reason=report.reason if report else None,
            main_exit_at=report.main_exit_at if report else None,
            stop_pending=bool(
                item.worker
                and self.engine.tasks[item.key].active_id == eid
                and (item.stop_reason or item.key in self.engine.switching)
            ),
            manual_action=item.manual_action,
            dispatch_seq=item.dispatch_seq,
        )

    def read_instance(self, task: TaskInstance, *, controls: bool = False) -> dict[str, object]:
        """Explain launch constraints and preserve the distinction between evidence and candidates.

        :param task: Current task instance.
        :param controls: Include retry terms for an authorized operator viewing one task.
        :returns: Public state and candidate actions.
        """
        spec = task.spec
        latest = self.engine.executions[task.attempts[-1]]
        active = self.engine.executions.get(task.active_id or 0)
        assigned = bool(active and active.worker)
        switching = spec.key in self.engine.switching
        reason = str(task.state)
        workers = []
        if task.state == TaskState.READY and active:
            if assigned:
                reason = "accepted" if active.accepted_at else "dispatched"
            else:
                workers = [self.read_worker(name) for name in self.names]
                for worker in workers:
                    if worker["connected"] and not spec.tags.issubset(
                        cast(list[str], worker["tags"])
                    ):
                        worker["reason"] = "tag_mismatch"
                reason = "waiting_for_worker"
        elif task.state == TaskState.WAIT_TIME:
            reason = "retry_at" if task.retry_at else "not_before"
        elif task.state == TaskState.WAIT_DEPENDENCY and task.decision:
            reason = task.decision.reason
        actions = list_actions(task, bool(active and active.dispatch_seq), switching)
        if not switching and active and not assigned:
            actions.append(ControlAction.MARK_AS_SUCCESS)
        if active and active.stop_reason:
            actions.clear()
        row: dict[str, object] = dict(
            key=spec.key,
            group=task.source.task_group_id if task.source else None,
            owner=self.engine.operations.find_owner(spec.key),
            version=task.task_instance_version,
            state=task.state,
            state_changed_at=self.engine.state_changed_at.get(
                (spec.key, task.task_instance_version)
            ),
            active_id=task.active_id,
            latest_id=task.attempts[-1],
            correction_count=task.correction_count,
            outcome=latest.outcome,
            dependencies=spec.depends,
            decision=task.decision,
            inputs=latest.inputs,
            reason="switching" if switching else reason,
            workers=workers,
            not_before=spec.not_before,
            retry_at=task.retry_at,
            deadline=latest.deadline_override or spec.deadline,
            tags=sorted(spec.tags),
            priority=get_priority(self.engine, task),
            timeout=spec.timeout,
            expected_exit_codes=spec.expected_exit_codes,
            actions=actions,
        )
        if controls:
            row.update(
                normal_retries=spec.retries,
                remaining_retries=remaining_retries(task, active) if active else None,
                registered_deadline=spec.deadline,
            )
        return row
