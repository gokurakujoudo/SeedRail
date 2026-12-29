"""Run authenticated readers against Windows services during real execution and recovery."""

import asyncio
import base64
from collections import Counter
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace

import httpx
import pytest
from capacity.capacity_samples import print_environment
from capacity.native_observations import NativeSamples
from capacity.native_services import (
    SCHEDULER,
    WORKER,
    CommandLoad,
    NativeServices,
    read_rows,
    stop_service,
)
from management_examples import open_monitor

OVERVIEW = "overview?start=2026-02-06&end=2026-02-09&mode=all"
GRID = "grid?group=prices.A&part="
LOGS = "executions/2/logs?stream=stdout"


async def read_portfolio(
    desk: httpx.AsyncClient, samples: NativeSamples, outages: Counter | None = None
) -> bool:
    """Time the first registered section, complete Grid and simultaneous detail reads.

    :param desk: Authenticated Management HTTP client.
    :param samples: Live observation window for this service pair.
    :param outages: Count specific unavailable endpoints only during a controlled outage.
    :returns: Whether the expected Scheduler answered the overview request.
    """
    source = samples.services.source
    trace = f"executions/2/dispatch?source={source}"

    async def read_page(path: str, metric: str) -> dict | None:
        """Measure one checked HTTP response.

        :param path: Authorized resource.
        :param metric: Metric label for this endpoint.
        :returns: Parsed body or None for a verified outage.
        """
        start = perf_counter()
        response = await desk.get(path)
        if outages is not None and response.status_code == 503:
            code = response.json()["code"]
            assert code in {"scheduler_unreachable", "worker_offline", "log_unavailable"}
            outages[code] += 1
            return None
        result = response.raise_for_status().json()
        samples.metrics[metric].append((perf_counter() - start) * 1000)
        assert result["source"] == source
        return result

    async def read_grid() -> None:
        """Read the current section before requesting the other two parts.

        :returns: None once the authorized grid has arrived.
        """
        start = perf_counter()
        current = await read_page(GRID + "current", "first_ms")
        if current is None:
            return
        history, plan = await asyncio.gather(
            read_page(GRID + "history", "history_ms"), read_page(GRID + "plan", "plan_ms")
        )
        if history is None or plan is None:
            return
        assert current["access_stamp"] == history["access_stamp"] == plan["access_stamp"]
        if current["revision"] != history["revision"] or current["revision"] != plan["revision"]:
            samples.discarded += 1
            return
        samples.metrics["complete_ms"].append((perf_counter() - start) * 1000)
        assert current["registered_total"] == history["registered_total"] == 6
        assert len(current["items"]) == 5 and not plan["items"]
        (quote,) = history["items"]
        assert quote["key"] == {"task_instance_id": "quote", "as_of_date": "2026-02-06"}
        assert quote["state"] == "Success"

    summary, dispatch, logs, _ = await asyncio.gather(
        read_page(OVERVIEW, "overview_ms"),
        read_page(trace, "dag_ms"),
        read_page(LOGS, "logs_ms"),
        read_grid(),
    )
    if summary is not None:
        assert summary["total"] == sum(summary["states"].values()) == 6
    if dispatch is not None:
        assert dispatch["frame"] and dispatch["access_stamp"]
        (fact,) = dispatch["conditions"]
        assert fact["used"] and fact["execution_id"] == 1 and fact["state"] == "Success"
    if logs is not None:
        assert (
            logs["complete"]
            and base64.b64decode(logs["data"]) == b"O" * samples.services.shape.size
        )
    return summary is not None


async def observe_recovery(
    desk: httpx.AsyncClient, samples: NativeSamples, fault: str, readers: int
) -> None:
    """Inject one isolated disruption while the input burst is draining.

    :param desk: Authorized Management client with a second, restricted identity.
    :param samples: Active counters for this trial.
    :param fault: A single change to the healthy concurrent-read control.
    :param readers: Number of simultaneous portfolio views per read round.
    :returns: None after the final successful round and full acknowledgement.
    """
    host = samples.services
    incident_start = None
    milestones = {}
    errors = Counter()
    while not host.is_drained():
        assert perf_counter() - samples.started < 120, (
            "Mixed load did not drain within 120 seconds."
        )
        samples.sample_queues()
        if fault == "restart" and not incident_start:
            running = read_rows(
                host.database,
                "SELECT execution_id FROM task_executions WHERE execution_id > 2 AND state='Running'",
            )
            if len(running) == 2:
                assert sorted(running) == [(3,), (4,)]
                incident_start = perf_counter()
                stop_service(host.scheduler)
                (host.root / "hold").unlink()
                host.scheduler = host.start_service(host.root, SCHEDULER)
                # Keep measuring HTTP outages while SQLite recovers its journal.
                # A read-only connection cannot perform recovery for the new owner.
                while True:
                    assert perf_counter() - samples.started < 120, (
                        "The restarted Scheduler did not serve the original portfolio in time."
                    )
                    responses = await asyncio.gather(
                        *(read_portfolio(desk, samples, errors) for _ in range(readers))
                    )
                    if any(responses):
                        break
                    await asyncio.sleep(0.2)
        if fault == "offline" and not incident_start:
            incident_start = perf_counter()
            host.workers["node0"] = host.start_service(host.root / "node0", WORKER)
        if incident_start:
            if "available_s" not in milestones:
                threshold = 4 if fault == "restart" else 2
                if read_rows(host.database, f"SELECT eid FROM assignments WHERE eid>{threshold}"):
                    milestones["available_s"] = perf_counter() - incident_start
            if "reconciled_s" not in milestones:
                query = (
                    "SELECT COUNT(*) FROM executions WHERE eid<=4 AND confirmed=revision AND done"
                )
                if read_rows(host.root / "node0/worker.sqlite", query) == [(4,)]:
                    milestones["reconciled_s"] = perf_counter() - incident_start
        await asyncio.gather(
            *(
                read_portfolio(desk, samples, errors if incident_start else None)
                for _ in range(readers)
            )
        )
        await asyncio.sleep(0.2)
    samples.wait_drain()
    if fault in {"restart", "offline"}:
        assert incident_start and "available_s" in milestones
        milestones.setdefault("reconciled_s", samples.ended - incident_start)
    await read_portfolio(desk, samples)
    assert samples.metrics["complete_ms"], "No complete Grid revision reached the reader."
    for path, status in [(LOGS, 403), (f"executions/2/dispatch?source={host.source}", 404)]:
        denied = await desk.get(path, headers=desk.viewer)
        assert (
            denied.status_code == status
            and not {"data", "conditions", "items"} & denied.json().keys()
        )
    samples.verify_results(
        f"C3 {fault} readers={readers}", stale=samples.discarded, **milestones, **errors
    )


async def run_mixed(host: NativeServices, fault: str, readers: int) -> None:
    """Access a real Scheduler over loopback from an in-process Management application.

    :param host: Service pair with two acknowledged warm-up commands.
    :param fault: Disruption after warm-up.
    :param readers: Concurrent readers of all four resources.
    :returns: None after checking service and view consistency.
    """
    async with httpx.AsyncClient(trust_env=False, timeout=4) as client:
        wire = SimpleNamespace(
            operator=host.operator,
            root=host.root,
            scheduler=SimpleNamespace(config=host.config),
            client=client,
        )
        async with open_monitor(wire) as desk:
            if fault == "offline":
                stop_service(host.workers["node0"])
                async with asyncio.timeout(15):
                    while (await desk.get("workers")).raise_for_status().json()["items"][0][
                        "reason"
                    ] != "offline":
                        await asyncio.sleep(0.1)
            if fault == "restart":
                (host.root / "hold").touch()
            samples = NativeSamples(host)
            host.submit_orders(
                [f"fund{i}" for i in range(4)], retry=fault == "retry", repeat=fault == "duplicate"
            )
            await observe_recovery(desk, samples, fault, readers)


@pytest.mark.parametrize(
    "fault,readers",
    [
        ("healthy", 1),
        ("healthy", 2),
        ("duplicate", 2),
        ("retry", 2),
        ("offline", 2),
        ("restart", 2),
    ],
)
def test_native_readers(tmp_path: Path, fault: str, readers: int) -> None:
    """Compare one and two readers, then vary one failure at a time with two readers.

    :param tmp_path: Private workspace.
    :param fault: Isolated fault or healthy control.
    :param readers: Number of readers per round.
    :returns: None after each process exits.
    """
    print_environment()
    with NativeServices(tmp_path / "mixed", CommandLoad(slots=2)) as host:
        host.warm_up()
        asyncio.run(run_mixed(host, fault, readers))
