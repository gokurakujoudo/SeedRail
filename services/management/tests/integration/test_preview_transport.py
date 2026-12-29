"""Compare real preview interpreters with the transport used by routine tests."""

from unittest.mock import patch

import pytest
from local_previews import open_evaluator
from scenarios.template_scenario import PRICING
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_management.config import preview_runner


def test_preview_transport():
    """Keep success, duplicate keys, UTF-8, request-local state and failure mapping.

    :returns: None after real interpreter and local transport responses agree.
    """
    request = dict(template="pricing", day="2026-02-06", parameters={"portfolio": "沪"})
    duplicate = PRICING + 'tasks.prices.argv: ["other"]\n'
    expected = preview_runner.run_preview(source=PRICING, **request)
    assert expected["preview"]["parameters"]["portfolio"] == "沪"
    with pytest.raises(ProtocolError, match="duplicate_instance_key"):
        preview_runner.run_preview(source=duplicate, **request)
    with pytest.raises(ProtocolError, match="invalid_group_preview"):
        preview_runner.run_preview(source="invalid", **request)

    with open_evaluator() as local, patch.object(preview_runner, "invoke_interpreter", local):
        with pytest.raises(ProtocolError, match="invalid_group_preview"):
            preview_runner.run_preview(source="invalid", **request)
        with pytest.raises(ProtocolError, match="duplicate_instance_key"):
            preview_runner.run_preview(source=duplicate, **request)
        result = preview_runner.run_preview(source=PRICING, **request)
        assert result == expected
        result["preview"]["parameters"].clear()
        assert preview_runner.run_preview(source=PRICING, **request) == expected
