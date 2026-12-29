"""Check the order of recovery observations without generating any load."""

import asyncio
from time import perf_counter
from unittest.mock import AsyncMock, Mock

import pytest
from capacity import test_mixed_load as workload


def test_wait_for_recovered_report(tmp_path, monkeypatch):
    """Require a fresh portfolio response before inspecting a restarted journal.

    :param tmp_path: Private directory holding the release marker.
    :param monkeypatch: Replace host operations with deterministic observations.
    :returns: None after an outage, two reader rounds and a journal check.
    :raises AssertionError: A database read raced the simulated service restart.
    :raises ObservationComplete: Raised and caught inside the test to stop before other probes.
    """
    (tmp_path / "hold").touch()
    samples = Mock(started=perf_counter())
    samples.services.root = tmp_path
    samples.services.is_drained.return_value = False
    monkeypatch.setattr(workload, "stop_service", Mock())
    reader = AsyncMock(side_effect=[False, False, True, False])
    monkeypatch.setattr(workload, "read_portfolio", reader)

    class ObservationComplete(Exception):
        """Stop once the first read after restart has been verified."""

    def check_journal(database, sql):
        """Expose two running valuations and check the next observation.

        :param database: Scheduler database identifier used by the observer.
        :param sql: Queue or assignment query.
        :returns: The two executions that must survive the restart.
        :raises ObservationComplete: The journal can now be queried safely.
        :raises AssertionError: The observer skipped the service readiness check.
        """
        assert database == samples.services.database
        if "Running" in sql:
            return [(3,), (4,)]
        assert "assignments" in sql and reader.await_count == 4
        raise ObservationComplete()

    monkeypatch.setattr(workload, "read_rows", check_journal)
    with pytest.raises(ObservationComplete):
        asyncio.run(workload.observe_recovery(Mock(), samples, "restart", 2))
    samples.services.start_service.assert_called_once()
