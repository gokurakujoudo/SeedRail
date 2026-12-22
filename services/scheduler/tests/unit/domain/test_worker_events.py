"""Verify errors from malformed cash desk messages."""

import pytest
from scenarios.cash_scenario import CUTOFF
from seedrail_scheduler.domain.worker_events import (
    ExecutionFinished,
    ExecutionStarted,
    WorkerSnapshot,
)


def test_invalid_worker_messages():
    """Reject bad settlement inputs with the offending values in the message.

    :returns: None.
    :raises AssertionError: A diagnostic omits its business context.
    """
    with pytest.raises(ValueError, match="cash-desk.*capacity=-1"):
        WorkerSnapshot("cash-desk", -1)
    with pytest.raises(ValueError, match="time zone.*execution 41"):
        ExecutionStarted(41, CUTOFF.replace(tzinfo=None))
    with pytest.raises(ValueError, match="execution 41.*exit_code=0.*disconnected"):
        ExecutionFinished(41, exit_code=0, error="disconnected")
    with pytest.raises(ValueError, match="execution 42.*exit_code=None.*error=None"):
        ExecutionFinished(42)
    with pytest.raises(ValueError, match="Execution 43.*integer.*False"):
        ExecutionFinished(43, False)
