"""Protect a scheduled continuation before its first execution becomes visible."""

import asyncio
from datetime import UTC, date, datetime

from config_examples import make_change, send_action
from management_examples import open_monitor
from rpc_scenarios import run_scenario
from scenarios.template_scenario import PRICING
from seedrail_contracts.task_definitions import InstanceKey
from seedrail_scheduler.domain.execution_records import ExecutionSuperseded


def test_reserve_queued_continuation(tmp_path):
    """A second operator cannot replace a queued Friday Seeder without confirmation.

    :param tmp_path: Private market and scheduler databases.
    :returns: None.
    :raises AssertionError: A late submission takes over a reserved business date.
    """

    async def switch_prices(wire, engine, host):
        """Switch the live quote feed while two operators request a continuation.

        :param wire: Local RPC transport.
        :param engine: Persistent scheduling service.
        :param host: Market worker.
        :returns: None.
        :raises AssertionError: The rejected request masks or replaces the original link.
        """
        async with open_monitor(wire) as desk:
            main = await send_action(desk, "config/import", make_change(source=PRICING), desk.admin)
            await send_action(
                desk,
                "config/publish",
                dict(
                    template="pricing",
                    head=main["version"],
                    active=True,
                    sequence=0,
                    request_id="activate",
                ),
                desk.admin,
            )

            async def request_prices(feed, include):
                """Send an independent request for Friday prices.

                :param feed: Selected pricing source.
                :param include: Whether to create the next-day instruction.
                :returns: Registration status.
                :raises httpx.HTTPStatusError: Unexpected service response.
                """
                body = make_change(
                    version=main["version"],
                    parameters=dict(portfolio="UK", source=feed),
                    day="2026-02-06",
                    include=include,
                )
                return (await send_action(desk, "seeders/run", body, desk.admin))["status"]

            assert await request_prices("exchange", False) == "registered"
            day = date(2026, 2, 6)
            eid = engine.tasks[InstanceKey('pricing("UK").prices', day)].active_id
            assert await request_prices("vendor", False) == "registered"
            assert engine.tasks[InstanceKey('pricing("UK").prices', day)].active_id == eid
            body = make_change(
                version=main["version"],
                parameters=dict(portfolio="UK", source="vendor"),
                day="2026-02-06",
                include=False,
            )
            plan = await send_action(desk, "seeders/history", body, desk.admin)
            assert plan["items"][0]["decision"] == "choose"
            confirmed = dict(
                body, confirmation=plan["confirmation"], selected=[plan["items"][0]["key"]]
            )
            receipt = await send_action(desk, "seeders/history", confirmed, desk.admin)
            assert receipt["status"] == "waiting"
            assert await request_prices("vendor", True) == "waiting"
            runtime = await desk.service.seed_service.delivery.read_runtime()
            assert runtime["reserved"] == [['pricing("UK").seeder', "2026-02-06"]]
            assert await request_prices("vendor", True) == "rejected"
            engine.commit_inputs(datetime.now(UTC), ExecutionSuperseded(eid))
            group = (await desk.get("seeders")).json()["groups"][0]
            assert group["history"][0]["status"] == "rejected"
            assert group["status"] == "paused"
            assert group["link"]["instance"]["version"] == 0
            assert len(engine.versions[InstanceKey('pricing("UK").seeder', day)]) == 1

    asyncio.run(run_scenario(tmp_path, switch_prices))
