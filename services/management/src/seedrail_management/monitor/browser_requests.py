"""Project personal request summaries without exposing stored commands."""

import json
from dataclasses import replace

from fastapi import Request
from seedrail_contracts.management_messages import OperatorCommand
from seedrail_contracts.rpc_transport import ProtocolError

from ..identity.access_store import DeskIdentity
from ..reviews.release_effects import temporary_effects
from .action_inputs import ActionInput, PreviewConfirmation
from .request_history import RequestHistory


class BrowserRequests(RequestHistory):
    """Correlate multiple browser views with the same durable desk request."""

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
            repair=task.repair,
            preview_id=preview,
            reserved=False,
            rule_effects=temporary_effects(spec),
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
            if request.state.browser and not item.expected_source:
                raise ProtocolError("missing_source", 422)
            return item
        if request.state.browser:
            raise ProtocolError("use_preview_confirmation", 422)
        return PreviewConfirmation.model_validate_json(body, strict=True, extra="forbid")
