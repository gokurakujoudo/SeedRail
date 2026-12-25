"""Record each market dispatch separately when a Worker withdraws before acceptance."""

import asyncio
from datetime import UTC, date, datetime, timedelta

from management_examples import open_monitor
from rpc_scenarios import run_scenario
from seedrail_contracts.task_definitions import InstanceKey, TaskSpec
from seedrail_scheduler.domain.execution_records import (
    ExecutionFinished,
    ExecutionStarted,
    WorkerSnapshot,
    WorkerUpdate,
)


def test_preserve_dispatch_times(tmp_path):
    """Show a declined reservation before and after a second dispatch.

    :param tmp_path: Private service databases and market host.
    :returns: None.
    :raises AssertionError: The old Worker appears to execute the second binding.
    """

    async def inspect_feed(wire, engine, host):
        """Simulate a log disk outage and operator reactivation of the same host.

        :param wire: Authorized service network.
        :param engine: Single-slot Scheduler.
        :param host: Isolated quotation host.
        :returns: None.
        :raises AssertionError: Assignment history or visibility differs from the journal.
        """
        async with open_monitor(wire) as desk:
            key = InstanceKey("london.fx", date(2026, 11, 6))
            first = datetime.now(UTC)
            resumed = first + timedelta(minutes=5)
            engine.commit_inputs(first, TaskSpec(key, argv=("quotes",)))
            engine.commit_inputs(
                first + timedelta(seconds=1),
                WorkerSnapshot("market", 1, online=False, managed=True),
                WorkerUpdate(1, "market", 1, None),
            )
            nodes = (await desk.get("workers")).raise_for_status().json()
            assert any(row["name"] == "market" for row in nodes["items"])
            assert (await desk.get("workers?name=inactive")).status_code == 404
            path = "workers?name=market"
            offline = (await desk.get(path)).raise_for_status().json()
            assert not offline["current"]
            original = offline["history"][0]
            assert original["state"] == "unaccepted" and not original["can_stop"]
            assert datetime.fromisoformat(original["dispatched_at"]) == first
            assert original["started_at"] is None and original["finished_at"] is None

            engine.commit_inputs(resumed, WorkerSnapshot("market", 1, managed=True))
            engine.commit_inputs(resumed, ExecutionStarted(1), ExecutionFinished(1, 0))
            after = (await desk.get(path)).raise_for_status().json()
            latest, earlier = after["history"]
            assert earlier == dict(original, state="reassigned")
            assert latest["state"] == "Success" and latest["dispatch_seq"] == 2
            assert latest["execution_id"] == earlier["execution_id"] == 1
            assert datetime.fromisoformat(latest["dispatched_at"]) == resumed
            view = (await desk.get(path, headers=desk.viewer)).raise_for_status().json()
            assert all(row["dispatched_at"] is None for row in view["history"])

    asyncio.run(run_scenario(tmp_path, inspect_feed))
