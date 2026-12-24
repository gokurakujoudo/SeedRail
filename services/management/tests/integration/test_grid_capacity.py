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
            for index in range(12):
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
                    for n in range(8 if index < 4 else 32)
                ]
                daily = replace(seed, as_of_date=day, tasks=(quote, *books))
                engine.submit_batch(f"batch{index}", daily)
                prior = key
                total += 1 + len(books)
                if index not in (3, 11):
                    continue
                times = []
                frames = []
                sizes = []
                repeated = engine.read_revision()

                async def read_grid():
                    """Read one immutable revision and retain duration and size.

                    :returns: Measured latency, response size and runtime snapshot.
                    """
                    start = time.perf_counter()
                    response = await desk.get("grid?anchor=prices&depth=16")
                    return (
                        1000 * (time.perf_counter() - start),
                        len(response.content),
                        response.json(),
                    )

                for _ in range(5):
                    for elapsed, size, data in await asyncio.gather(
                        *(read_grid() for _ in range(4))
                    ):
                        times.append(elapsed)
                        sizes.append(size)
                        assert data["total"] == total and data["revision"] == repeated
                    start = time.perf_counter()
                    engine.commit_inputs(datetime.now(UTC), daily)
                    frames.append(1000 * (time.perf_counter() - start))
                    repeated = engine.read_revision()
                tracemalloc.start()
                try:
                    response = await desk.get("grid?group=prices.A")
                    assert response.json()["total"] == total
                    peak = tracemalloc.get_traced_memory()[1]
                finally:
                    tracemalloc.stop()
                with capsys.disabled():
                    print(
                        f"Grid sample {total} cells, 4 readers, p50 {statistics.median(times):.1f} ms, p95 {sorted(times)[18]:.1f} ms, size {max(sizes)} bytes, static peak {peak} bytes, median frame {statistics.median(frames):.1f} ms",
                        flush=True,
                    )

    asyncio.run(run_scenario(tmp_path, read_portfolios))
