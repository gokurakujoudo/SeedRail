"""Store immutable decisions alongside the frame that acted on a desk request."""

import json
import sqlite3
from collections.abc import Mapping

from seedrail_contracts.management_messages import OperatorCommand
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.task_definitions import InstanceKey, TaskState
from seedrail_scheduler.domain.execution_records import TaskExecution, TaskInstance
from seedrail_scheduler.domain.frame_events import SchedulerFrame
from seedrail_scheduler.runtime.manual_runs import remaining_retries


class OperatorRecords:
    """Share the Scheduler writer connection, including its transaction boundary."""

    def __init__(self, db: sqlite3.Connection) -> None:
        """Attach to an existing journal.

        :param db: Single writer connection.
        :returns: None.
        """
        self.db = db

    def find_owner(self, key: InstanceKey) -> str | None:
        """Find the creator recorded independently of the current attempt.

        :param key: Logical task identity.
        :returns: Stable principal for temporary tasks, otherwise None.
        """
        row = self.db.execute(
            "SELECT principal FROM temporary_owners WHERE task=? AND day=?",
            (key.task_instance_id, key.as_of_date.isoformat()),
        ).fetchone()
        return row[0] if row else None

    def find_receipt(
        self, principal: str, request_id: str, command: OperatorCommand | None = None
    ) -> dict[str, object] | None:
        """Read a decision even after the original task version has been replaced.

        :param principal: Request owner.
        :param request_id: Original desk identifier.
        :param command: Optional resubmission to compare with the first delivery.
        :returns: Original decision or None when unseen.
        :raises ProtocolError: The retry key now describes a different operation.
        """
        row = self.db.execute(
            "SELECT command,receipt FROM operator_receipts WHERE principal=? AND request_id=?",
            (principal, request_id),
        ).fetchone()
        if not row:
            return None
        if command and json.loads(row[0]) != command.model_dump(mode="json"):
            raise ProtocolError("operation_conflict")
        return dict(json.loads(row[1]))

    def save_receipt(
        self,
        command: OperatorCommand,
        frame: SchedulerFrame,
        task: TaskInstance | None,
        executions: Mapping[int, TaskExecution],
        revision: int,
        previous: TaskState | None,
        previous_priority: int | None,
        overrides: Mapping[int, int],
    ) -> None:
        """Record acceptance or rejection before releasing the frame transaction.

        :param command: Verified operation, one per input frame.
        :param frame: Completed scheduling step.
        :param task: Current logical instance, absent for unknown keys.
        :param executions: Immutable attempts indexed by their execution IDs.
        :param previous: Logical state before this request.
        :param previous_priority: Dispatch precedence before applying this request.
        :param overrides: Effective per-execution recovery priorities.
        :param revision: Committed frame number.
        :returns: None.
        :raises sqlite3.Error: The entire frame must be rolled back.
        """
        key = command.get_key()
        control = command.control
        error = (
            frame.control_errors[-1]
            if control
            else next(
                (
                    row.reason
                    for row in frame.receipts
                    if row.key == key and row.status == "rejected"
                ),
                "",
            )
        )
        eid = None
        if task and not error:
            if not control:
                self.db.execute(
                    "INSERT INTO temporary_owners VALUES(?,?,?)",
                    (key.task_instance_id, key.as_of_date.isoformat(), command.principal),
                )
            eid = task.attempts[-1]
            if command.temporary and command.temporary.repair:
                self.db.execute(
                    "INSERT INTO repair_links VALUES (?,?)",
                    (eid, command.temporary.repair.execution_id),
                )
        status = "rejected" if error else "stopping" if eid in frame.stop_requests else "accepted"
        result = dict(
            status=status,
            reason=error,
            principal=command.principal,
            request_id=command.request_id,
            source=command.source,
            action=control.action if control else "temporary",
            key=dict(task_instance_id=key.task_instance_id, as_of_date=key.as_of_date.isoformat()),
            previous_state=previous,
            expected_version=control.expected_version if control else None,
            version=task.task_instance_version if task else None,
            execution_id=eid,
            execution_number=len(task.attempts) if task and eid else None,
            state=task.state if task else None,
            frame=revision,
            processed_at=frame.at.isoformat(),
        )
        if task and eid and (not control or control.action in ("mark_as_ready", "force_rerun")):
            result.update(
                previous_priority=previous_priority,
                priority=overrides.get(eid, task.spec.priority),
                remaining_retries=remaining_retries(task, executions[eid]),
            )
        self.db.execute(
            "INSERT INTO operator_receipts VALUES(?,?,?,?)",
            (
                command.principal,
                command.request_id,
                command.model_dump_json(),
                json.dumps(result),
            ),
        )
