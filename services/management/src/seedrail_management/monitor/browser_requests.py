"""Project personal request summaries without exposing stored commands."""

import json
from dataclasses import replace

from fastapi import Request
from seedrail_contracts.management_messages import OperatorCommand
from seedrail_contracts.rpc_transport import ProtocolError

from ..identity.access_store import DeskIdentity
from .action_inputs import ActionInput, PreviewConfirmation
from .desk_actions import DeskActions


class BrowserRequests(DeskActions):
    """Correlate multiple browser views with the same durable desk request."""

    def list_requests(self, user: DeskIdentity) -> dict[str, object]:
        """Return unresolved actions and recent decisions for this principal.

        :param user: Verified caller.
        :returns: Sanitized summaries in descending registration order.
        """
        rows = self.db.execute(
            """SELECT requests.*,stop_watch.id AS watching FROM requests
        LEFT JOIN stop_watch USING(actor,id) WHERE actor=? AND
        (receipt IS NULL OR stop_watch.id IS NOT NULL OR requests.rowid IN
        (SELECT rowid FROM requests WHERE actor=? ORDER BY rowid DESC LIMIT 100))
        ORDER BY requests.rowid DESC""",
            (user.principal, user.principal),
        )
        items: list[dict[str, object]] = []
        for row in rows:
            cmd = OperatorCommand.model_validate_json(row["command"])
            if not user.allows_access(
                "read_temporary" if cmd.one_off else "read_formal", cmd.scope
            ):
                continue
            result = json.loads(row["receipt"] or "{}")
            status = result.get("status", "pending_lookup")
            if status == "stopping" and not row["watching"]:
                status = "stop_resolved"
            items.append(
                dict(
                    request_id=cmd.request_id,
                    key=cmd.get_key(),
                    source=cmd.source,
                    action=cmd.control.action if cmd.control else "temporary",
                    status=status,
                    execution_id=result.get("execution_id"),
                )
            )
        return dict(items=items)

    def read_snapshot(self, user: DeskIdentity, preview: str) -> dict[str, object]:
        """Show the private command only until its first registration.

        :param user: Authenticated preview owner.
        :param preview: Server-generated preview key.
        :returns: Unsubmitted definition or the existing submission summary.
        :raises ProtocolError: Ownership or current grants do not permit reading.
        """
        user.require_access("one_off_task_execute")
        claim = self.db.execute(
            """SELECT r.id,r.receipt,r.command FROM preview_claims p JOIN requests r
        ON r.actor=p.owner AND r.id=p.request_id WHERE p.owner=? AND p.preview=?""",
            (user.principal, preview),
        ).fetchone()
        if claim:
            command = OperatorCommand.model_validate_json(claim["command"])
            user.require_access("one_off_task_execute", command.scope)
            return (
                dict(json.loads(claim["receipt"]))
                if claim["receipt"]
                else dict(request_id=claim["id"], status="pending_lookup")
            )
        task = self.read_preview(user, preview)
        spec = task.freeze_task("preview")
        return dict(
            status="preview",
            preview_id=preview,
            reserved=False,
            definition=replace(spec, env=tuple((key, "[hidden]") for key, _ in spec.env)),
        )

    def resolve_input(
        self, user: DeskIdentity, request: Request, body: bytes
    ) -> ActionInput | PreviewConfirmation:
        """Restore a frozen intent or parse a new decision.

        :param user: Caller authenticated after reading the body.
        :param request: Public endpoint, including any opaque identifier.
        :param body: Untrusted JSON payload.
        :returns: Validated action for the shared writer.
        :raises ProtocolError: Invalid route, unavailable request or missing version context.
        :raises ValueError: Invalid body.
        """
        keys = request.path_params
        if keys and json.loads(body) != {}:
            raise ProtocolError("unexpected_parameters", 422)
        if "request_id" in keys:
            row = self.db.execute(
                "SELECT body FROM requests WHERE actor=? AND id=?",
                (user.principal, keys["request_id"]),
            ).fetchone()
            if not row:
                raise ProtocolError("unknown_operation", 404)
            model = ActionInput if "action" in json.loads(row[0]) else PreviewConfirmation
            return model.model_validate_json(row[0]).model_copy(update={"reconfirm": True})
        if "preview" in keys:
            return PreviewConfirmation(
                preview_id=keys["preview"], request_id="web-" + keys["preview"]
            )
        if request.url.path.endswith("/operations"):
            item = ActionInput.model_validate_json(body, strict=True, extra="forbid")
            if self.sessions.cookie in request.cookies and not item.expected_source:
                raise ProtocolError("missing_source", 422)
            return item
        if self.sessions.cookie in request.cookies:
            raise ProtocolError("use_preview_confirmation", 422)
        return PreviewConfirmation.model_validate_json(body, strict=True, extra="forbid")
