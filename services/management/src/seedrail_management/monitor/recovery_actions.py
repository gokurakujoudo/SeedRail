"""Bind cascade requests to authenticated folder grants before forwarding them."""

import json
from typing import Any
from urllib.parse import urlencode

from fastapi import Request
from seedrail_contracts.cascade_requests import CascadeRequest, RecoveryEnvelope
from seedrail_contracts.rpc_transport import ProtocolError

from ..identity.access_store import DeskIdentity
from .desk_actions import DeskActions


async def route_recovery(
    desk: DeskActions, request: Request, user: DeskIdentity, body: bytes = b""
) -> dict[str, Any]:
    """Record an explicit confirmation once and reconcile only through reads.

    :param desk: Existing authenticated Management gateway.
    :param request: User request checked by the session middleware.
    :param user: Authenticated principal and effective grants.
    :param body: Original request without user-supplied grants.
    :returns: Authorized graph, acceptance receipt, or personal history.
    :raises ValueError: The request body is invalid.
    :raises ProtocolError: The operator lacks permission or access changed in flight.
    """
    user.require_access("task_execute")
    folders = tuple(sorted(user.allowed_folders("task_execute")))
    if not body:
        args = urlencode(dict(principal=user.principal, folders=json.dumps(folders)))
        return await desk.call_scheduler("cascades?" + args)
    query = CascadeRequest.model_validate_json(body, strict=True)
    confirm = request.url.path.endswith("/run")
    command = RecoveryEnvelope(
        principal=user.principal, folders=folders, request=query, confirm=confirm
    )
    if confirm:
        with desk.db:
            desk.store.write_event(
                user.principal,
                "cascade",
                "submitted",
                request_id=query.request_id,
                task_instance_id=query.key.task_instance_id,
                as_of_date=query.key.as_of_date.isoformat(),
            )
    result = await desk.call_scheduler("cascades", command)
    if desk.sessions.check_request(request) != user:
        raise ProtocolError("grants_changed", 403)
    return result
