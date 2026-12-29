"""Read selected, historical and projected tasks independently on the same page."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import patch

from management_examples import open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_contracts.task_definitions import TaskState
from seedrail_management.management_command import parse_grants
from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted


async def read_part(desk, params, headers, part):
    """Request a single public layer of this page.

    :param desk: Management client.
    :param params: Date and graph filters.
    :param headers: Read permissions for the current principal.
    :param part: Requested slice of the visible graph.
    :returns: Public projection with no private handoffs or receipts.
    """
    response = await desk.get("grid", params=params | dict(part=part), headers=headers)
    result = response.raise_for_status().json()
    assert "handoffs" not in result and not any(k.startswith("_") for k in result)
    return result


def test_grid_parts(tmp_path):
    """Keep the running quote visible while the historical receipt query is pending.

    :param tmp_path: Private test journal and Scheduler workspace.
    :returns: None.
    """

    async def inspect_parts(wire, engine, host):
        """Read a Friday close, a live Monday valuation and a suspended Tuesday.

        :param wire: In-process service transport.
        :param engine: Scheduler with a single Worker.
        :param host: Registered market host.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            friday = replace(make_seed(wire.root), scope=("", "market"))
            engine.submit_batch("friday", friday)
            eid = engine.tasks[friday.tasks[0].key].active_id
            engine.commit_inputs(
                datetime.now(UTC), ExecutionStarted(eid), ExecutionFinished(eid, 0)
            )
            monday = replace(make_seed(wire.root, 9), scope=("", "nav"))
            engine.submit_batch("monday", monday)
            engine.commit_inputs(
                datetime.now(UTC), ExecutionStarted(engine.tasks[monday.tasks[0].key].active_id)
            )
            tuesday = replace(make_seed(wire.root, 10), scope=("", "nav"))
            paused = replace(tuesday.tasks[0], initial_state=TaskState.PAUSED)
            engine.submit_batch("tuesday", replace(tuesday, tasks=(paused,)))
            module = "seedrail_scheduler.rpc.grid_queries"
            user = desk.service.store.set_access(parse_grants("operator", "task_view@nav"))
            revision = engine.read_revision()
            stamps = set()
            for query, headers in [
                (dict(group="prices.A"), desk.admin),
                (dict(anchor="valuation"), desk.admin),
                (dict(anchor="valuation"), {"Authorization": "Bearer " + user}),
            ]:
                params = dict(end="2026-02-11", **query)
                full = (await desk.get("grid", params=params, headers=headers)).json()

                with patch(module + ".find_handoffs", side_effect=AssertionError):
                    with patch(module + ".read_registrations", side_effect=AssertionError):
                        current = await read_part(desk, params, headers, "current")
                    history = await read_part(desk, params, headers, "history")
                with patch(module + ".GridQueries.read_cell", side_effect=AssertionError):
                    plan = await read_part(desk, params, headers, "plan")
                for result in (current, history, plan):
                    assert result["source"] == full["source"] and result["revision"] == revision
                    assert result["access_stamp"] == full["access_stamp"]
                    assert result["registered_total"] == 3
                    assert result["registered_counts"] == full["registered_counts"]
                assert [t["state"] for t in current["items"]] == ["Running", "Paused"]
                assert [t["state"] for t in history["items"]] == ["Success"]
                assert history["items"] + current["items"] == full["items"]
                assert not current["batches"] and not plan["batches"]
                assert history["batches"] == full["batches"]
                assert not plan["items"] and not plan["forecasts"]
                stamps.add(full["access_stamp"])
            # The same journal revision may have been read under two scopes.
            assert len(stamps) == 2
            user = desk.service.store.set_access(parse_grants("operator", "task_view@market"))
            reduced = await read_part(desk, params, {"Authorization": "Bearer " + user}, "current")
            assert reduced["access_stamp"] not in stamps and not reduced["items"]
            assert engine.read_revision() == revision
            params = dict(group="prices.A", center="2026-02-06", center_id="quotes")
            current = (await desk.get("grid", params=params | dict(part="current"))).json()
            assert current["total"] == 3
            assert not (await desk.get("grid", params=params | dict(part="history"))).json()[
                "items"
            ]
            assert (await desk.get("grid?group=prices.A&part=mistake")).status_code == 422

    asyncio.run(run_scenario(tmp_path, inspect_parts))
