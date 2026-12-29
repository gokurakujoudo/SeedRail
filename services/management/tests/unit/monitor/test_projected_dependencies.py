"""Inspect a future NAV built from a new settlement step and a prior closing quote."""

import asyncio
from datetime import UTC, date, datetime
from unittest.mock import patch

from config_examples import make_change, send_action
from management_examples import open_monitor
from rpc_scenarios import run_scenario
from scenarios.template_scenario import PRICING, make_request
from seedrail_contracts.task_definitions import InstanceKey
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
)
from seedrail_seeder.task_templates import preview_seed


def test_trace_future_close(tmp_path):
    """Trace the NEW feed and Friday close without reserving Monday's portfolio.

    :param tmp_path: Isolated configuration and Scheduler databases.
    :returns: None.
    """

    async def inspect_market(wire, engine, host):
        """Select the future valuation, including cross-day and same-day inputs.

        :param wire: Test service network.
        :param engine: Registered pricing desk.
        :param host: Local market Worker.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            fx = PRICING.replace('"pricing"', '"fx"')
            new = (
                PRICING
                + """
tasks.settle.argv: ["settle"]
tasks.prices.depends: tasks.settle | groups.fx(portfolio).prices(as_of_date=calendars.ALL_WEEKDAYS.prev_bd(as_of_date))
tasks.settle.depends: groups.fx(portfolio).prices
"""
            )
            for group, old, source in (("pricing", PRICING, new), ("fx", fx, fx)):
                day = date(2026, 2, 6)
                seed = await preview_seed(make_request(wire.root, old, day, portfolio="UK"))
                engine.submit_batch(group, seed)
                main = await send_action(
                    desk, "config/import", make_change(group, source=source), desk.admin
                )
                await send_action(
                    desk,
                    "config/publish",
                    make_change(group, head=main["version"], active=True, sequence=0),
                    desk.admin,
                )
            revision = engine.read_revision()
            params = dict(anchor='pricing("UK").prices', start="2026-02-09", end="2026-02-09")
            result = (await desk.get("grid", params=params, headers=desk.viewer)).json()
            extra = await desk.get("grid", params=params | dict(part="plan"), headers=desk.viewer)
            assert extra.json()["items"] == result["items"]
            assert extra.json()["forecasts"] == result["forecasts"]
            assert result["total"] == 1
            friday = result["items"][0]
            assert friday["key"] == dict(task_instance_id='fx("UK").prices', as_of_date=str(day))
            assert friday["task_id"] == "prices"
            plans = {p["key"]["task_instance_id"]: p for p in result["forecasts"]}
            assert set(plans) == {'pricing("UK").settle', 'pricing("UK").prices', 'fx("UK").prices'}
            assert plans['pricing("UK").settle']["parents"] == [plans['fx("UK").prices']["key"]]
            assert plans['pricing("UK").prices']["parents"] == [
                friday["key"],
                plans['pricing("UK").settle']["key"],
            ]
            assert plans['pricing("UK").prices']["official"] == 1
            assert engine.read_revision() == revision
            assert "argv" not in str(result) and "exchange" not in str(result)
            assert not any(k.startswith("_") for k in result)

    asyncio.run(run_scenario(tmp_path, inspect_market))


def test_confirm_seeder_origins(tmp_path):
    """Link Friday's actual submission but never a manual reprioritization.

    :param tmp_path: Isolated journals for a single market desk.
    :returns: None.
    """

    async def settle_monday(wire, engine, host):
        """Trace Friday to Monday using both the read-only and operating accounts.

        :param wire: Local streams used by the three services.
        :param engine: Authorized pricing database.
        :param host: Market Worker with one slot.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            text = PRICING.replace("seeder.initial_state", "tasks.prices.initial_state")
            main = await send_action(desk, "config/import", make_change(source=text), desk.admin)
            version = main["version"]
            await send_action(
                desk,
                "config/publish",
                make_change(head=version, active=True, sequence=0),
                desk.admin,
            )
            request = make_change(
                day="2026-02-06", version=version, parameters=dict(portfolio="UK")
            )
            await send_action(desk, "seeders/run", request, desk.admin)
            friday = engine.tasks[InstanceKey('pricing("UK").seeder', date(2026, 2, 6))]
            token = dict(friday.spec.env)["SEEDRAIL_CONTINUATION"]
            await send_action(
                desk,
                "seeders/advance",
                dict(day="2026-02-09", execution=friday.active_id),
                {"Authorization": "Bearer " + token},
            )
            eid = friday.active_id
            engine.commit_inputs(
                datetime.now(UTC), ExecutionStarted(eid), ExecutionFinished(eid, 0)
            )
            for access in (desk.admin, desk.viewer):
                result = (await desk.get('grid?group=pricing("UK")', headers=access)).json()
                query = dict(group='pricing("UK")')
                live = await desk.get("grid", params=query | dict(part="current"), headers=access)
                old = await desk.get("grid", params=query | dict(part="history"), headers=access)
                current, history = live.json()["items"], old.json()["items"]
                assert len(history) == 1 and history[0]["task_id"] == "seeder"
                assert len(current) == 3 and all(i in result["items"] for i in current + history)
                edges = [i["created_by"] for i in current if "created_by" in i]
                assert len(edges) == 2 and edges[0] == edges[1]
                assert ("execution_id" in edges[0]) == (access == desk.admin)
                assert edges[0]["key"]["as_of_date"] == "2026-02-06"
            query = dict(group='pricing("UK")', start="2026-02-09")
            cells = (await desk.get("grid", params=query)).json()["items"]
            assert not any(row.get("created_by") for row in cells)
            prices = InstanceKey('pricing("UK").prices', date(2026, 2, 9))
            engine.commit_inputs(
                datetime.now(UTC), TaskControl(prices, ControlAction.MARK_AS_READY, priority=8500)
            )
            after = (await desk.get('grid?group=pricing("UK")')).json()["items"]
            assert [i["task_id"] for i in after if i.get("created_by")] == ["seeder"]
            desk.service.db.execute(
                "UPDATE seed_runs SET info=json_set(info,'$.runtime_source','foreign_market')"
            )
            foreign = (await desk.get('grid?group=pricing("UK")')).json()["items"]
            assert not any(i.get("created_by") for i in foreign)
            desk.service.db.execute(
                "UPDATE seed_runs SET info=json_set(info,'$.runtime_source',?)", (engine.source,)
            )
            engine.operations.db.execute("DELETE FROM seed_results")
            orphaned = (await desk.get('grid?group=pricing("UK")')).json()["items"]
            assert len(orphaned) == 4 and not any(i.get("created_by") for i in orphaned)

    asyncio.run(run_scenario(tmp_path, settle_monday))


def test_discard_changed_projections(tmp_path):
    """Never merge stale, ambiguous or excessively large forecasts into a live grid.

    :param tmp_path: Pricing registry with a single future transition.
    :returns: None.
    """

    async def check_projection(wire, engine, host):
        """Emulate publication changes and competing group IDs on the same business day.

        :param wire: Local test sockets.
        :param engine: Trading desk on Friday.
        :param host: Quotation host.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            main = await send_action(desk, "config/import", make_change(source=PRICING), desk.admin)
            await send_action(
                desk,
                "config/publish",
                make_change(head=main["version"], active=True, sequence=0),
                desk.admin,
            )
            seed = await preview_seed(
                make_request(wire.root, PRICING, date(2026, 2, 6), portfolio="UK")
            )
            engine.submit_batch("prices", seed)
            query = 'grid?group=pricing("UK")&end=2026-02-09'
            module = "seedrail_management.monitor.grid_forecast"
            from seedrail_management.monitor.grid_forecast import read_publication, send_message

            db = desk.service.store.db
            row = read_publication(db, "pricing")
            with patch(module + ".read_publication", side_effect=[row, row, None]):
                result = (await desk.get(query)).json()
                assert not result["forecasts"] and result["forecasts_truncated"]

            async def race_snapshot(client, peer, path, payload):
                """Invalidate the first read between projection and traversal.

                :param client: Private client.
                :param peer: Scheduler address.
                :param path: Grid resolution path.
                :param payload: Frozen frame reference.
                :returns: Upstream response.
                :raises httpx.HTTPError: The snapshot was rejected.
                """
                return await send_message(
                    client, peer, path, payload.model_copy(update=dict(revision=0))
                )

            with patch(module + ".send_message", race_snapshot):
                result = (await desk.get(query)).json()
                assert not result["forecasts"] and result["forecasts_truncated"]
            day = dict(
                day="2026-02-09",
                group='pricing("UK")',
                names=["fx"] * 4001,
                seeder='pricing("UK").seeder',
                not_before="2026-02-09T18:00:00Z",
                paused=False,
                skipped=False,
            )
            with patch(module + ".project_interval", return_value=dict(days=[day])):
                result = (await desk.get(query)).json()
                assert not result["forecasts"] and result["forecasts_truncated"]
                assert "fx" not in str(result)

    asyncio.run(run_scenario(tmp_path, check_projection))
