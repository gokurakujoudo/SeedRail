"""Check unambiguous replay of the desk's order-sensitive inputs."""

import pytest
from scenarios.pricing_scenario import EXCHANGE, MINUTE, OPEN_TIME
from seedrail_contracts.task_definitions import TaskSpec
from seedrail_scheduler.domain.execution_records import (
    DispatchExpired,
    ExecutionAccepted,
    ExecutionStarted,
    ExecutionSuperseded,
)
from seedrail_scheduler.store.journal_codec import decode_inputs, encode_inputs


def test_distinguish_market_reports():
    """Preserve typed reports with identical payloads and subsecond timestamps.

    :returns: None.
    :raises AssertionError: A start, expiration or stop changes type during replay.
    """
    events = (
        TaskSpec(EXCHANGE, timeout=MINUTE, tags={"market", "backup"}),
        ExecutionAccepted(5),
        ExecutionStarted(5, OPEN_TIME.replace(microsecond=201)),
        DispatchExpired(5),
        ExecutionSuperseded(5),
    )
    assert decode_inputs(encode_inputs(events)) == events
    with pytest.raises(ValueError, match="UnknownReport"):
        decode_inputs('[["UnknownReport",{}]]')
