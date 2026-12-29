"""Record operator intent before delivery and reconcile uncertain requests by reading only."""

import json
import time
from dataclasses import replace
from typing import cast
from urllib.parse import urlencode
from uuid import uuid4

import httpx
from fastapi import Request
from seedrail_contracts.cascade_requests import RecoveryEnvelope
from seedrail_contracts.management_messages import DeskControl, OperatorCommand, TemporaryTask
from seedrail_contracts.rpc_transport import ProtocolError, send_message

from ..identity.access_store import (
    AccessStore,
    DeskIdentity,
    ManagementSettings,
)
from ..identity.folder_access import EXECUTE, TEMPORARY, folder_path
from ..identity.web_sessions import WebSessions
from ..reviews.release_effects import temporary_effects
from .action_inputs import ActionInput, PreviewConfirmation


class DeskActions:
    """Manage the two durable halves of an operator request."""

    def __init__(
        self, store: AccessStore, config: ManagementSettings, client: httpx.AsyncClient
    ) -> None:
        """Connect to one preconfigured runtime.

        :param store: Operator journal.
        :param config: Management settings.
        :param client: Host-owned loopback transport.
        :returns: None.
        """
        self.store = store
        self.sessions = WebSessions(store, config)
        self.db = store.db
        self.peer = config.scheduler
        self.client = client
        self.next_check = 0.0

    async def call_scheduler(
        self, path: str, command: OperatorCommand | RecoveryEnvelope | None = None
    ) -> dict[str, object]:
        """Deliver a single operation without following redirects or retrying writes.

        :param path: Internal route.
        :param command: Authenticated operation, absent on reads.
        :returns: Parsed response.
        :raises ProtocolError: The upstream service declined or did not answer.
        """
        try:
            response = await send_message(self.client, self.peer, "management/" + path, command)
            return dict(response.json())
        except httpx.HTTPStatusError as error:
            raise ProtocolError(
                error.response.json()["code"], error.response.status_code
            ) from error
        except httpx.HTTPError as error:
            raise ProtocolError("scheduler_unreachable", 503) from error

    def save_preview(self, user: DeskIdentity, body: bytes) -> dict[str, object]:
        """Persist a private preview without reserving a task or a Worker.

        :param user: Authenticated creator.
        :param body: Resolved command fields.
        :returns: Opaque snapshot ID and normalized constraints.
        :raises ProtocolError: Temporary execution is forbidden.
        :raises ValueError: A field violates the Seed or Worker contract.
        """
        user.require_access(TEMPORARY)
        task = TemporaryTask.model_validate_json(body, strict=True, extra="forbid")
        scope = folder_path(self.db, task.folder_id)
        user.require_access(TEMPORARY, scope)
        if task.repair:
            user.require_access(EXECUTE, scope)
        spec = task.freeze_task("preview")
        identity = uuid4().hex
        with self.db:
            self.db.execute(
                "INSERT INTO previews VALUES(?,?,?)",
                (identity, user.principal, task.model_dump_json()),
            )
            self.store.write_event(user.principal, "preview", "created", context=identity)
        return dict(
            preview_id=identity,
            as_of_date=task.as_of_date,
            rule_effects=temporary_effects(spec),
            definition=replace(spec, env=tuple((key, "[hidden]") for key, _ in spec.env)),
            reserved=False,
        )

    def read_preview(self, user: DeskIdentity, identity: str) -> TemporaryTask:
        """Allow only the original caller to confirm a frozen snapshot.

        :param user: Current identity.
        :param identity: Opaque preview ID.
        :returns: Unchanged definition.
        :raises ProtocolError: The snapshot is unavailable to this caller.
        """
        row = self.db.execute(
            "SELECT payload FROM previews WHERE id=? AND owner=?", (identity, user.principal)
        ).fetchone()
        if not row:
            raise ProtocolError("preview_unavailable", 403)
        task = TemporaryTask.model_validate_json(row[0])
        scope = folder_path(self.db, task.folder_id)
        user.require_access(TEMPORARY, scope)
        if task.repair:
            user.require_access(EXECUTE, scope)
        return task

    async def lookup_request(self, cmd: OperatorCommand) -> dict[str, object]:
        """Query the original database without resending the action.

        :param cmd: Stored delivery envelope.
        :returns: Original decision and current execution facts or a reconfirmation prompt.
        :raises ProtocolError: Runtime unavailable or replaced.
        """
        result = await self.call_scheduler(
            f"receipts/{cmd.request_id}?principal={cmd.principal}&source={cmd.source}"
        )
        receipt = cast(dict[str, object] | None, result["receipt"])
        if isinstance(receipt, dict):
            self.store.save_decision(cmd, receipt)
            execution = cast(dict[str, object] | None, result["execution"])
            if receipt.get("status") == "stopping" and execution and execution["finished_at"]:
                self.store.record_stop(cmd, execution)
            (execution or {}).pop("inputs", None)
            return {**receipt, "execution": execution}
        return dict(request_id=cmd.request_id, status="confirmation_required")

    async def submit_action(
        self, user: DeskIdentity, item: ActionInput | PreviewConfirmation, request: Request
    ) -> dict[str, object]:
        """Authorize each attempt, serialize first registration and fence later resends.

        :param user: Verified caller.
        :param item: Public action or confirmation.
        :param request: Credential rechecked immediately before delivery.
        :returns: Original decision, pending lookup or reconfirmation prompt.
        :raises ProtocolError: Permission, idempotency or Scheduler conflict.
        :raises sqlite3.Error: No mutation is sent if intent storage failed.
        """
        control = None
        task = None
        if isinstance(item, ActionInput):
            if not user.allows_access(TEMPORARY):
                user.require_access(EXECUTE)
            control = DeskControl(
                key=item.key,
                action=item.action,
                expected_version=item.expected_version,
                priority=item.priority,
                guarded_binding=item.guarded_binding,
                reason=item.reason,
                expected_execution_id=item.expected_execution_id,
                expected_state=item.expected_state,
                expected_correction=item.expected_correction,
            )
        if isinstance(item, PreviewConfirmation):
            task = self.read_preview(user, item.preview_id)
        body = item.model_dump_json(exclude={"reconfirm"})
        actor = user.principal
        if control:
            params = urlencode(
                dict(
                    task_instance_id=control.key.task_instance_id, as_of_date=control.key.as_of_date
                )
            )
            snapshot = await self.call_scheduler("identity?" + params)
            one_off = snapshot["owner"] is not None
            scope = tuple(cast(list[str], snapshot["scope"]))
            user.require_access(TEMPORARY if one_off else EXECUTE, scope)
        else:
            assert task
            one_off = True
            snapshot = await self.call_scheduler("identity")
            scope = folder_path(self.db, task.folder_id)
        source = str(snapshot["source"])
        cmd = OperatorCommand(
            source=source,
            principal=actor,
            scope=scope,
            one_off=one_off,
            request_id=item.request_id,
            control=control,
            temporary=task,
            identity=uuid4().hex if task else "",
        )
        if isinstance(item, ActionInput) and (
            item.expected_source not in (None, source)
            or (item.guarded_binding and not item.expected_source)
        ):
            raise ProtocolError("runtime_changed")
        if self.sessions.check_request(request) != user:
            raise ProtocolError("grants_changed", 403)
        with self.db:
            fresh = self.db.execute(
                "INSERT OR IGNORE INTO requests VALUES(?,?,?,?,NULL)",
                (actor, item.request_id, body, cmd.model_dump_json()),
            ).rowcount
            if fresh:
                if isinstance(item, PreviewConfirmation):
                    self.db.execute(
                        "INSERT OR IGNORE INTO preview_claims VALUES(?,?,?)",
                        (actor, item.preview_id, item.request_id),
                    )
                self.store.record_action(
                    cmd,
                    "submitted",
                    context=item.preview_id if isinstance(item, PreviewConfirmation) else "",
                )
        if not fresh:
            saved = self.db.execute(
                "SELECT * FROM requests WHERE actor=? AND id=?", (actor, item.request_id)
            ).fetchone()
            if saved["body"] != body:
                raise ProtocolError("operation_conflict")
            cmd = OperatorCommand.model_validate_json(saved["command"])
            if cmd.scope != scope or cmd.one_off != one_off:
                raise ProtocolError("scope_changed")
            if cmd.source != source:
                raise ProtocolError("runtime_changed")
            if saved["receipt"]:
                return dict(json.loads(saved["receipt"]))
            decision = await self.lookup_request(cmd)
            if not item.reconfirm or decision["status"] != "confirmation_required":
                return decision
            if self.sessions.check_request(request) != user:
                raise ProtocolError("grants_changed", 403)
            with self.db:
                self.store.record_action(cmd, "reconfirmed")
        try:
            result = await self.call_scheduler("commands", cmd)
        except ProtocolError as error:
            if error.status < 500:
                with self.db:
                    self.db.execute(
                        "UPDATE requests SET receipt=? WHERE actor=? AND id=? AND receipt IS NULL",
                        (
                            json.dumps(
                                dict(
                                    status="rejected", reason=error.code, request_id=cmd.request_id
                                )
                            ),
                            actor,
                            item.request_id,
                        ),
                    )
                raise
            with self.db:
                self.store.record_action(cmd, "pending_lookup", context=error.code)
            return dict(request_id=cmd.request_id, status="pending_lookup")
        self.store.save_decision(cmd, result)
        return result

    async def run_cycle(self) -> None:
        """Poll uncertain receipts without sending any delayed user command.

        :returns: None. Unreachable runtimes remain pending for later lookup.
        """
        if time.monotonic() < self.next_check:
            return
        self.next_check = time.monotonic() + 5
        rows = self.db.execute(
            "SELECT command FROM requests LEFT JOIN stop_watch USING(actor,id) WHERE receipt IS NULL OR stop_watch.actor IS NOT NULL"
        ).fetchall()
        for row in rows:
            try:
                await self.lookup_request(OperatorCommand.model_validate_json(row[0]))
            except ProtocolError:
                continue
