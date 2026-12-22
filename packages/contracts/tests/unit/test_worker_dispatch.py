"""Verify immutable Worker requests independently of the service packages."""

from datetime import date

import pytest
from seedrail_contracts.task_definitions import InstanceKey
from seedrail_contracts.worker_dispatch import DispatchRequest


def order_fields():
    """Describe an exchange close without any machine-specific configuration.

    :returns: Test-owned dispatch values.
    """
    return dict(
        source="closing",
        execution_id=42,
        key=InstanceKey("rates", date(2026, 2, 9)),
        version=0,
        attempt=1,
        worker="pricing",
        argv=("publish.exe", "private-value"),
    )


def test_replay_payload():
    """Preserve identity and private arguments without printing them.

    :returns: None.
    """
    request = DispatchRequest(**order_fields(), env=(("PASSWORD", "private-value"),))
    assert DispatchRequest.model_validate_json(request.model_dump_json()) == request
    assert "private-value" not in repr(request)
    with pytest.raises(ValueError):
        request.version = 3


@pytest.mark.parametrize(
    "fields",
    [
        dict(argv=("daily.cmd",)),
        dict(env=(("api", "s"), ("API", "q"))),
        dict(argv=("bad\0program",)),
        dict(source=" "),
        dict(execution_id=True),
    ],
)
def test_invalid_commands(fields):
    """Reject ambiguous Windows commands without printing values.

    :param fields: Invalid execution fields.
    :returns: None.
    """
    with pytest.raises(ValueError):
        DispatchRequest(**(order_fields() | fields))
