"""Verify pagination under a live heartbeat without collecting timing samples."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime

from management_examples import open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_contracts.task_definitions import InstanceKey, TaskDependency, TaskState
from seedrail_scheduler.domain.execution_records import WorkerSnapshot


def test_read_paused_portfolios(tmp_path):
    """Read all 601 paused books across the Grid and overview page boundaries.

    :param tmp_path: Private trading desk journal and service settings.
    :returns: None.
    :raises AssertionError: A concurrent heartbeat changed the visible portfolio.
    """

    async def read_portfolios(wire, engine, host):
        """Collect each book once with no business commands dispatched.

        :param wire: Authorized loopback clients.
        :param engine: Scheduler owning the registered books.
        :param host: Isolated Worker supplied by the scenario.
        :returns: None.
        :raises AssertionError: Counts, identities or page boundaries changed.
        """
        async with open_monitor(wire) as desk:
            seed = make_seed(wire.root)
            price = replace(seed.tasks[0], initial_state=TaskState.PAUSED)
            books = [
                replace(
                    price,
                    key=InstanceKey(f"nav.{index:03d}", seed.as_of_date),
                    task_id=f"nav.{index:03d}",
                    depends=TaskDependency(price.key),
                )
                for index in range(600)
            ]
            tasks = (price, *books)
            engine.submit_batch("closing-books", replace(seed, tasks=tasks))
            expected = {task.key.task_instance_id for task in tasks}
            url = f"overview?start={seed.as_of_date}&end={seed.as_of_date}&mode=all"

            async def advance_heartbeat():
                """Advance the journal while both views read the paused batch.

                :returns: None.
                :raises AssertionError: A paused book was dispatched.
                """
                await asyncio.sleep(0)
                engine.commit_inputs(datetime.now(UTC), WorkerSnapshot("market", 1))
                assert not engine.current_frame.dispatches

            grid, summary, _ = await asyncio.gather(
                desk.get("grid?group=prices.A"), desk.get(url), advance_heartbeat()
            )
            page = grid.raise_for_status().json()
            assert page["registered_counts"] == {"Paused": 601}
            assert len(page["items"]) == 600
            cursor = page["next_page"]
            tail = await desk.get(
                "grid",
                params=dict(group="prices.A", before=cursor["day"], before_id=cursor["task"]),
            )
            last = tail.raise_for_status().json()
            assert len(last["items"]) == 1 and not last["next_page"]
            assert {
                item["key"]["task_instance_id"] for item in page["items"] + last["items"]
            } == expected
            first = summary.raise_for_status().json()
            assert first["total"] == first["states"]["Paused"] == 601
            seen = list(first["items"])
            assert len(seen) == 50
            for offset in range(50, 601, 50):
                response = await desk.get(url + f"&offset={offset}")
                seen.extend(response.raise_for_status().json()["items"])
            assert len(seen) == 601
            assert {item["key"]["task_instance_id"] for item in seen} == expected
            assert not engine.list_pending_dispatches()

    asyncio.run(run_scenario(tmp_path, read_portfolios))
