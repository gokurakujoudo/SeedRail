"""Read portfolio histories without splitting a desk at a page boundary."""

import asyncio
from dataclasses import replace

from management_examples import open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_management.management_command import parse_grants


async def browse_portfolios(wire, engine, host):
    """Check date filters, frozen rights and unrelated temporary tasks.

    :param wire: Isolated HTTP channels and pricing commands.
    :param engine: Scheduler with a registered exchange Worker.
    :param host: Worker attached to that host.
    :returns: None.
    """
    async with open_monitor(wire) as desk:
        for day in (9, 10, 11):
            engine.submit_batch(str(day), make_seed(wire.root, day))
        friday = make_seed(wire.root)
        engine.submit_batch("prior", replace(friday, task_group_id="feed.A", scope=("", "feed")))
        order = dict(as_of_date="2026-02-10", argv=["price-check.exe"], initial_state="Paused")
        preview = (await desk.post("temporary-tasks/preview", json=order)).json()
        result = await desk.post(
            "temporary-tasks",
            json=dict(request_id="adhoc", preview_id=preview["preview_id"]),
        )
        assert result.json()["status"] == "accepted"
        revision = engine.read_revision()
        page = "instances?tree=true&limit=1"
        first = (await desk.get(page)).json()
        assert (first["total"], first["group_total"]) == (5, 3)
        assert first["items"][0]["group"] == "feed.A"
        second = (await desk.get(page + "&offset=1")).json()
        assert [r["key"]["as_of_date"] for r in second["items"]] == [
            "2026-02-11",
            "2026-02-10",
            "2026-02-09",
        ]
        monday = second["items"][-1]
        assert monday["state_changed_at"] and monday["state"] == "WaitDependency"
        assert monday["total_attempts"] == 1 and monday["version"] == 0
        assert monday["configurable"] and monday["template"] == "prices"
        assert "argv" not in monday and "dependencies" not in monday
        third = (await desk.get(page + "&offset=2")).json()["items"][0]
        assert third["temporary"] and not third["template"] and not third["latest_id"]
        assert "price-check" not in str(third)
        assert (await desk.get(page + "&offset=3")).json()["items"] == []
        bounds = "&start=2026-02-09&end=2026-02-10"
        selection = (await desk.get(page + bounds + "&state=WaitDependency")).json()
        assert selection["items"] == second["items"][1:]
        assert selection["total"] == 2 and selection["group_total"] == 1
        assert (await desk.get("instances?start=2026-02-11")).json()["total"] == 1
        assert (await desk.get("instances?end=2026-02-06")).json()["total"] == 1
        invalid = await desk.get(page + "&start=2026-02-11&end=2026-02-09")
        assert invalid.status_code == 422 and invalid.json()["code"] == "invalid_range"
        viewer = (await desk.get(page, headers=desk.viewer)).json()
        assert viewer["group_total"] == 2
        row = viewer["items"][0]
        assert row["limited"] and not row["configurable"]
        assert row["total_attempts"] is row["latest_id"] is row["template"] is None
        auth = parse_grants("editor", "task_view@feed,task_group_config_view@feed")
        headers = {"Authorization": "Bearer " + desk.service.store.set_access(auth)}
        scoped = (await desk.get(page, headers=headers)).json()
        assert scoped["total"] == scoped["group_total"] == 1
        row = scoped["items"][0]
        assert row["configurable"] and row["template"] == "prices" and row["limited"]
        runtime = (await desk.get(page, headers=desk.other)).json()["items"][0]
        assert not runtime["configurable"] and runtime["latest_id"]
        assert runtime["template"] == "prices"
        assert revision == engine.read_revision()


def test_browse_portfolios(tmp_path):
    """Load whole visible task histories for the selected business dates.

    :param tmp_path: Test-owned service databases and working directories.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, browse_portfolios))
