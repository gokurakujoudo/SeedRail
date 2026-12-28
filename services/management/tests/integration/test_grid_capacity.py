"""Measure a bounded trading grid with increasing date ranges and shared inputs."""

import asyncio
import statistics
import time
import tracemalloc
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

from management_examples import open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_contracts.task_definitions import InstanceKey, TaskDependency, TaskState
from seedrail_scheduler.domain.execution_records import WorkerSnapshot


def test_measure_grid(tmp_path, capsys):
    """Measure response size and observed latency without setting a hardware SLA.

    :param tmp_path: Isolated runtime.
    :param capsys: Report observed measurements for this machine.
    :returns: None.
    """

    async def read_portfolios(wire, engine, host):
        """Run four readers over a calendar chain and increasing fan-out.

        :param wire: Local HTTP hosts.
        :param engine: Private test journal.
        :param host: Worker used for registration.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            seed = make_seed(wire.root)
            prior = None
            total = 0
            for index in range(26):
                day = date(2026, 2, 2) + timedelta(days=index)
                key = InstanceKey("prices", day)
                quote = replace(
                    seed.tasks[0],
                    key=key,
                    depends=TaskDependency(prior) if prior else None,
                    initial_state=TaskState.PAUSED,
                )
                books = [
                    replace(
                        quote,
                        key=InstanceKey(f"nav.{n}", day),
                        task_id=f"nav.{n}",
                        depends=TaskDependency(key),
                    )
                    for n in range(8 if index < 4 else 32 if index < 12 else 29)
                ]
                daily = replace(seed, as_of_date=day, tasks=(quote, *books))
                engine.submit_batch(f"batch{index}", daily)
                prior = key
                total += 1 + len(books)
                if total not in {36, 300, 600, 720}:
                    continue
                if total <= 600:
                    graph = await desk.get("grid?anchor=prices")
                    assert graph.json()["total"] == total
                for readers in (0, 1, 4):
                    await measure_trading_desk(desk, engine, total, readers, capsys)

    asyncio.run(run_scenario(tmp_path, read_portfolios))


async def measure_trading_desk(desk, engine, total, readers, capsys):
    """Measure committed frames and concurrent reads of an unchanged portfolio.

    :param desk: Local Management client.
    :param engine: Real Scheduler and SQLite journal.
    :param total: Registered instances visible to this principal.
    :param readers: Concurrent full-range requests per sample.
    :param capsys: Isolated run output.
    :returns: None.
    :raises AssertionError: A page missed, repeated or mutated a registered task.
    """
    times = []
    frames = []
    latency = []
    sizes = []
    for _ in range(5):
        revision = engine.read_revision()
        # Queue one heartbeat with the reads, measuring queueing independently
        # of actual execution time. A heartbeat cannot alter these paused cells.
        samples = await asyncio.gather(
            *(read_portfolio_pages(desk, revision, total, True) for _ in range(readers)),
            record_heartbeat(engine, time.perf_counter()),
        )
        for elapsed, size in samples[:-1]:
            times.append(elapsed)
            sizes.append(size)
        latency.append(samples[-1][0])
        frames.append(samples[-1][1])
        # The heartbeat commits exactly one inputs record and one frame.
        assert revision + 2 == engine.read_revision()
        assert len(engine.executions) == total
        assert not any(run.dispatched_at for run in engine.executions.values())
    # Separate allocation sampling keeps tracing overhead out of the timings.
    tracemalloc.start()
    try:
        revision = engine.read_revision()
        await asyncio.gather(*(read_portfolio_pages(desk, revision, total) for _ in range(readers)))
        peak = tracemalloc.get_traced_memory()[1]
        assert engine.read_revision() == revision
    finally:
        tracemalloc.stop()
    median = f"{statistics.median(times):.1f}" if times else "N/A"
    p95 = f"{sorted(times)[(len(times) * 95 - 1) // 100]:.1f}" if times else "N/A"
    with capsys.disabled():
        print(
            f"Grid | cells {total} | readers {readers} | median {median} ms | p95 {p95} ms"
            f" | latency {statistics.median(latency):.2f} ms"
            f" | median frame {statistics.median(frames):.2f} ms | peak {peak} B"
            f" | response {max(sizes or [0])} B | errors 0",
            flush=True,
        )


async def record_heartbeat(engine, scheduled):
    """Measure a Worker heartbeat sharing the event loop with Grid requests.

    :param engine: Scheduler receiving the heartbeat.
    :param scheduled: Time at which all readers and the heartbeat became runnable.
    :returns: Milliseconds from scheduling to completion and actual processing time.
    :raises sqlite3.Error: The frame could not be committed.
    """
    start = time.perf_counter()
    engine.commit_inputs(datetime.now(UTC), WorkerSnapshot("market", 1))
    end = time.perf_counter()
    return 1000 * (end - scheduled), 1000 * (end - start)


async def read_portfolio_pages(desk, revision, total, ticking=False):
    """Follow the date and ID cursor across authorized registered instances.

    :param desk: Read-only Management caller.
    :param revision: Committed Scheduler revision before the sample.
    :param total: Expected universe, including cells after the first page.
    :param ticking: One heartbeat can arrive during a timed sample.
    :returns: End-to-end elapsed milliseconds and response bytes.
    :raises AssertionError: Total counts, evidence or page boundaries drift.
    :raises httpx.HTTPStatusError: A read failed.
    """
    start = time.perf_counter()
    query = {"group": "prices.A"}
    seen = set()
    size = 0
    while True:
        response = (await desk.get("grid", params=query)).raise_for_status()
        size += len(response.content)
        result = response.json()
        assert result["revision"] in {revision, revision + (2 if ticking else 0)}
        assert result["registered_total"] == total
        assert result["registered_counts"] == {"Paused": total}
        assert not result["batches_incomplete"]
        receipts = [d for b in result["batches"] for d in b["days"]]
        assert sum(len(d["changes"]) for d in receipts) == len(result["items"])
        for item in result["items"]:
            key = item["key"]
            identity = (key["as_of_date"], key["task_instance_id"])
            assert identity not in seen
            seen.add(identity)
        cursor = result["next_page"]
        if not cursor:
            break
        query.update(before=cursor["day"], before_id=cursor["task"])
    assert len(seen) == total
    return 1000 * (time.perf_counter() - start), size
