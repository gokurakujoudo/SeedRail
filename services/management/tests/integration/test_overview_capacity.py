"""Compare identical quote frames with zero, one and four authenticated readers."""

import asyncio
import statistics
import time
import tracemalloc
from dataclasses import replace
from datetime import UTC, datetime
from math import ceil

from management_examples import open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_contracts.task_definitions import InstanceKey, TaskDependency

URL = "overview?start=2026-02-06&end=2026-02-06&mode=all"


def measure_tail(samples):
    """Use nearest rank for the 95th percentile, including the slowest small sample.

    :param samples: Elapsed milliseconds for one cohort.
    :returns: Rounded p95, or no result for the control cohort.
    """
    return round(sorted(samples)[ceil(len(samples) * 0.95) - 1], 2) if samples else None


def capture_business(engine):
    """Snapshot task and dispatch facts, independently of observation timestamps.

    :param engine: Runtime shared by the desk and the sole frame writer.
    :returns: Invariant execution, evidence and event history.
    """
    db = engine.operations.db
    return (
        dict(engine.executions),
        repr(engine._events),
        *(
            db.execute("SELECT * FROM " + table).fetchall()
            for table in (
                "assignments",
                "dispatch_intents",
                "dependency_edges",
                "hook_offsets",
                "hook_events",
            )
        ),
    )


async def measure_cohort(engine, desk, count, readers):
    """Interleave an unchanged capacity frame with each burst of HTTP queries.

    :param engine: Sole ledger writer.
    :param desk: Private authenticated Management HTTP client.
    :param count: Expected current logical tasks across pages.
    :param readers: Simultaneous observers scheduled per burst.
    :returns: Latency, peak allocation, largest payload and failed request counts.
    """
    queries, frames, sizes = [], [], []
    errors = 0
    snapshot = capture_business(engine)
    revision = engine.read_revision()
    now = datetime.now(UTC)

    async def fetch_summary():
        """Measure the two-service read and check counts before pagination.

        :returns: None. Latency excludes assertions and body decoding.
        """
        nonlocal errors
        start = time.perf_counter()
        response = await desk.get(URL)
        queries.append((time.perf_counter() - start) * 1000)
        sizes.append(len(response.content))
        if not response.is_success:
            errors += 1
            return
        page = response.json()
        assert page["total"] == sum(page["states"].values()) == count
        assert len(page["items"]) == min(50, count)
        assert page["states"]["Ready"] == 1 and page["states"]["WaitDependency"] == count - 1

    async def tick_writer(start):
        """Measure queue delay through durable commit, including competing readers.

        :param start: Intended submission time immediately before scheduling the readers.
        :returns: None.
        """
        await asyncio.sleep(0)
        engine.commit_inputs(now, engine.workers["market"])
        frames.append((time.perf_counter() - start) * 1000)
        assert not engine.current_frame.dispatches

    for _ in range(20):
        await asyncio.gather(
            *(fetch_summary() for _ in range(readers)), tick_writer(time.perf_counter())
        )
    result = dict(
        tasks=count,
        readers=readers,
        p50_ms=round(statistics.median(queries), 2) if queries else None,
        p95_ms=measure_tail(queries),
        frame_p50_ms=round(statistics.median(frames), 2),
        frame_p95_ms=measure_tail(frames),
        bytes=max(sizes, default=0),
    )
    tracemalloc.start()
    try:
        await asyncio.gather(
            *(fetch_summary() for _ in range(readers)), tick_writer(time.perf_counter())
        )
        result["peak_bytes"] = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    result["errors"] = errors
    assert not errors and engine.read_revision() == revision + 42
    assert snapshot == capture_business(engine)
    return result


def test_measure_overview(tmp_path, capsys):
    """Record local response costs and verify the first oversized page.

    :param tmp_path: Temporary HTTP services and journals.
    :param capsys: Print reproducible capacity rows to the caller.
    :returns: None.
    """

    async def value_books(wire, engine, host):
        """Add books waiting for the same market price, booking that price only once.

        :param wire: Loopback service transport.
        :param engine: Private step scheduler.
        :param host: Isolated market worker.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            seed = make_seed(wire.root)
            quote = seed.tasks[0]
            start = 1
            for size in (36, 300, 600, 900):
                items = [quote] if start == 1 else []
                for i in range(start, size):
                    name = f"book.{i:04d}"
                    items.append(
                        replace(
                            quote,
                            key=InstanceKey(name, seed.as_of_date),
                            task_id=name,
                            depends=TaskDependency(quote.key),
                        )
                    )
                engine.submit_batch(str(size), replace(seed, tasks=tuple(items)))
                assert len(engine.list_pending_dispatches()) == 1
                for readers in (0, 1, 4):
                    row = await measure_cohort(engine, desk, size, readers)
                    with capsys.disabled():
                        print("Overview", row, flush=True)
                seen = []
                for offset in range(0, size, 50):
                    current = (await desk.get(URL + "&offset=" + str(offset))).json()
                    seen.extend(item["key"]["task_instance_id"] for item in current["items"])
                assert seen == sorted(set(seen)) and len(seen) == size
                start = size

    asyncio.run(run_scenario(tmp_path, value_books))
