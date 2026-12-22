"""Restrict public operation bodies to user-supplied fields only."""

from seedrail_contracts.management_messages import DeskControl, RequestKey
from seedrail_contracts.rpc_messages import WireRecord


class ActionInput(DeskControl):
    """Identify a public request without accepting an actor from the client.

    :param expected_source: Database displayed when opening a control.
    :param request_id: Stable retry key.
    :param reconfirm: Explicit operator decision after an unknown delivery.
    """

    request_id: RequestKey
    expected_source: str | None = None
    reconfirm: bool = False


class PreviewConfirmation(WireRecord):
    """Confirm an immutable preview without accepting new command fields.

    :param preview_id: Opaque reference to a caller-owned snapshot.
    :param request_id: Stable retry key.
    :param reconfirm: Operator confirmation after recovery.
    """

    preview_id: RequestKey
    request_id: RequestKey
    reconfirm: bool = False
