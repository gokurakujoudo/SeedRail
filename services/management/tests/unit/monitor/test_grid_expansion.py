"""Follow London close dependencies one business date and one direction at a time."""

import asyncio
import json
from dataclasses import replace
from datetime import date

from management_examples import open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    DependencyRule,
    InstanceKey,
    TaskDependency,
    TaskState,
)
from seedrail_management.management_command import parse_grants


def register_steps(wire, engine, hidden=()):
    """Prepare a long Monday workflow with several paths through adjacent dates.

    :param wire: Local RPC test folder.
    :param engine: Private market runtime.
    :param hidden: Pricing tasks registered under a neighboring desk.
    :returns: Display keys for individual requests.
    """
    seed = make_seed(wire.root)
    keys = {}

    def add_step(day, name, *parents):
        """Add one pricing dependency without starting the command.

        :param day: February business date.
        :param name: Unique pricing or audit step.
        :param parents: Direct requirements.
        :returns: None.
        """
        key = keys[name] = InstanceKey(name, date(2026, 2, day))
        steps = tuple(TaskDependency(keys[parent]) for parent in parents)
        spec = replace(
            seed.tasks[0],
            task_id=name,
            key=key,
            depends=DependencyGroup(DependencyRule.ALL, steps) if steps else None,
            initial_state=TaskState.PAUSED,
        )
        scope = ("", "outside" if name in hidden else "inside")
        engine.submit_batch(
            name, replace(seed, as_of_date=key.as_of_date, tasks=(spec,), scope=scope)
        )

    add_step(5, "settled")
    add_step(6, "carry", "settled")
    add_step(6, "close", "carry")
    add_step(6, "report", "close")
    add_step(9, "open", "close", "settled")
    add_step(9, "prices", "open")
    add_step(9, "fx", "prices")
    add_step(9, "adjust", "fx")
    add_step(9, "checks", "adjust")
    add_step(9, "nav", "checks")
    add_step(9, "approve", "nav")
    add_step(9, "archive", "approve", "open")
    add_step(10, "currency")
    add_step(10, "roll", "archive", "currency")
    add_step(10, "reconcile", "roll")
    add_step(10, "publish", "reconcile")
    return {
        name: dict(task_instance_id=name, as_of_date=key.as_of_date.isoformat())
        for name, key in keys.items()
    }


def test_expand_settlement(tmp_path):
    """Include all same-day steps and stop at each first cross-date link.

    :param tmp_path: Isolated settlement workflow.
    :returns: None.
    """

    async def inspect_links(wire, engine, host):
        """Keep each expansion local to the visible task and selected direction.

        :param wire: Private service fixtures.
        :param engine: London Scheduler.
        :param host: Registered Worker.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            keys = register_steps(wire, engine)

            async def trace_links(*steps, **overrides):
                """Replay the operator's link selections on one snapshot.

                :param steps: Ordered pairs of task name and traversal direction.
                :param overrides: Date, anchor or size restrictions.
                :returns: Query metadata and the chosen cells by name.
                """
                clicks = [dict(key=keys[name], direction=direction) for name, direction in steps]
                params = dict(
                    anchor="nav", start="2026-02-09", end="2026-02-09", expand=json.dumps(clicks)
                )
                response = await desk.get("grid", params=params | overrides)
                result = response.raise_for_status().json()
                return result, {cell["key"]["task_instance_id"]: cell for cell in result["items"]}

            first, cells = await trace_links()
            assert not first["truncated"]
            assert set(cells) == {
                "settled",
                "close",
                "open",
                "prices",
                "fx",
                "adjust",
                "checks",
                "nav",
                "approve",
                "archive",
                "roll",
            }
            assert cells["close"]["parents"] == []
            assert cells["close"]["expandable"] == ["upstream"]
            assert cells["roll"]["expandable"] == ["downstream"]
            assert cells["archive"]["parents"] == [keys["approve"]]
            assert cells["archive"]["expandable"] == []
            assert cells["open"]["expandable"] == []
            assert cells["nav"]["expandable"] == []
            assert cells["roll"]["parents"] == [keys["archive"]]
            _, cross = await trace_links(
                ("archive", "upstream"), ("close", "downstream"), ("roll", "upstream")
            )
            assert cross == cells
            prior = ("close", "upstream")
            earlier = ("carry", "upstream")
            _, upstream = await trace_links(earlier, prior, prior)
            assert set(upstream) == set(cells) | {"carry"}
            assert upstream["close"]["expandable"] == []
            assert upstream["carry"]["expandable"] == ["upstream"]
            assert upstream["carry"]["parents"] == []
            _, linked = await trace_links(prior, earlier, limit=12)
            assert set(linked) == set(upstream)
            assert linked["carry"]["parents"] == [keys["settled"]]
            assert not linked["carry"]["expandable"]
            _, expanded = await trace_links(prior, earlier, ("roll", "downstream"))
            assert set(expanded) == set(upstream) | {"reconcile"}
            assert expanded["roll"]["parents"] == [keys["archive"]]
            assert expanded["reconcile"]["expandable"] == ["downstream"]
            assert expanded["settled"]["expandable"] == []
            limited, smaller = await trace_links(prior, limit=11)
            assert limited["truncated"] and set(smaller) == set(cells)
            assert (await trace_links(anchor="unknown"))[0]["total"] == 0
            for invalid in ["not-json", '[{"direction":"sideways"}]']:
                assert (
                    await desk.get("grid", params=dict(anchor="nav", expand=invalid))
                ).status_code == 422
            assert (
                await desk.get(
                    "grid",
                    params=dict(
                        group="prices.A",
                        expand=json.dumps([dict(key=keys["close"], direction="upstream")]),
                    ),
                )
            ).status_code == 422

    asyncio.run(run_scenario(tmp_path, inspect_links))


def test_limit_neighbors(tmp_path):
    """Show a neighboring desk's state without traversing its workflow.

    :param tmp_path: Market and portfolio service data.
    :returns: None.
    """

    async def inspect_boundary(wire, engine, host):
        """Keep formal neighbors separate from another desk's private commands.

        :param wire: Private RPC connections.
        :param engine: London portfolio desk.
        :param host: Registered Worker.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            keys = register_steps(wire, engine, ("checks", "approve"))
            token = desk.service.store.set_access(parse_grants("trader", "task_view@inside"))
            headers = {"Authorization": "Bearer " + token}
            body = dict(
                argv=["audit.exe"],
                as_of_date="2026-02-09",
                depends=keys["nav"],
                initial_state="Paused",
            )
            preview = (await desk.post("temporary-tasks/preview", json=body)).json()
            payload = dict(preview_id=preview["preview_id"], request_id="reconcile")
            task = (await desk.post("temporary-tasks", json=payload)).json()["key"]
            assert task["task_instance_id"] in (await desk.get("grid?anchor=nav")).text
            steps = [
                dict(key=keys["checks"], direction="upstream"),
                dict(key=keys["approve"], direction="downstream"),
                dict(key=task, direction="upstream"),
            ]
            params = dict(anchor="nav", expand=json.dumps(steps))
            restricted = (await desk.get("grid", params=params, headers=headers)).json()
            assert restricted["total"] == 3
            approve, checks, nav = restricted["items"]
            assert approve["masked"] and checks["masked"]
            assert checks["parents"] == [] and approve["parents"] == [keys["nav"]]
            assert nav["parents"] == [keys["checks"]]
            assert all(not item["expandable"] for item in restricted["items"])
            params["anchor"] = "checks"
            hidden = (await desk.get("grid", params=params, headers=headers)).json()
            assert hidden["total"] == 0 and not hidden["truncated"]
            group = (await desk.get("grid?group=prices.A", headers=headers)).json()
            assert "checks" not in str(group) and "approve" not in str(group)

    asyncio.run(run_scenario(tmp_path, inspect_boundary))


def test_link_settlements(tmp_path):
    """Offer both directions when a close is between two selected business dates.

    :param tmp_path: Private settlement records.
    :returns: None.
    """

    async def inspect_close(wire, engine, host):
        """Keep Friday's price source and report independent until each is requested.

        :param wire: Local HTTP clients.
        :param engine: Settlement runtime.
        :param host: Registered Worker.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            seed = make_seed(wire.root)

            def add_task(name, day, *parents):
                """Give each valuation a fixed pricing date.

                :param name: Stable task name.
                :param day: February business day.
                :param parents: Required inputs.
                :returns: Rendered logical key.
                """
                key = InstanceKey(name, date(2026, 2, day))
                inputs = tuple(TaskDependency(p) for p in parents)
                spec = replace(
                    seed.tasks[0],
                    key=key,
                    task_id=name,
                    initial_state=TaskState.PAUSED,
                    depends=DependencyGroup(DependencyRule.ALL, inputs) if inputs else None,
                )
                engine.submit_batch(
                    f"{name}-{day}", replace(seed, as_of_date=key.as_of_date, tasks=(spec,))
                )
                return key

            prior = add_task("valuation", 5)
            spot = add_task("source", 6)
            close = add_task("close", 6, prior, spot)
            add_task("report", 6, close)
            add_task("valuation", 9, close)
            result = (await desk.get("grid?anchor=valuation")).json()
            assert result["total"] == 3
            bridge = result["items"][0]
            assert bridge["expandable"] == ["upstream", "downstream"]
            for direction, expected in [("upstream", "source"), ("downstream", "report")]:
                steps = [dict(key=bridge["key"], direction=direction)]
                params = dict(anchor="valuation", expand=json.dumps(steps))
                response = (await desk.get("grid", params=params)).json()
                assert response["total"] == 4
                assert response["items"][1]["key"]["task_instance_id"] == expected

    asyncio.run(run_scenario(tmp_path, inspect_close))
