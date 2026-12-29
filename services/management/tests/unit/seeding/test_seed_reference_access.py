"""Recheck the reader of a receipt after a different desk registered the batch."""

import asyncio
import json
from datetime import date

from config_examples import make_change, send_action
from management_examples import open_monitor
from rpc_scenarios import run_scenario
from scenarios.template_scenario import PRICING
from seedrail_management.management_command import parse_grants
from unit.seeding.test_history_visibility import MARKET, register_prices
from unit.seeding.test_seed_graph import publish_template

SOURCE = (
    PRICING.replace('"pricing"', '"fund_nav"')
    + """
quotes: groups.market_close(portfolio)
seeder.depends: quotes.validate_prices(as_of_date=quotes.seeder.business_calendar.prev_bd(parse_ymd("20261124")))
"""
)


def test_protect_seed_references(tmp_path):
    """Prevent the history list and the current link from restoring a hidden dependency.

    :param tmp_path: Per-test runtime and desk journals.
    :returns: None.
    :raises AssertionError: A reader can recover a hidden input or loses an authorized one.
    """

    async def inspect_receipts(wire, engine, host):
        """Review the same registration with different grants and a changed runtime.

        :param wire: Isolated HTTP transport.
        :param engine: Scheduler holding the two registered groups.
        :param host: Local Worker.
        :returns: None.
        :raises AssertionError: The historical view ignores a change in scope or runtime.
        """
        async with open_monitor(wire) as desk:
            folders = []
            for name in ("Market", "NAV"):
                folder = await send_action(
                    desk, "config/create_folder", make_change(name=name, parent_id=""), desk.admin
                )
                folders.append(folder["folder_id"])
            market, nav = folders
            await publish_template(
                desk, "market_close", PRICING.replace('"pricing"', '"market_close"'), market
            )
            version = await publish_template(desk, "fund_nav", SOURCE, nav)
            register_prices(engine, date(2026, 11, 23), market, "validate_prices")
            request = make_change(
                **version,
                day="2026-12-21",
                parameters=dict(portfolio="UK"),
                task_names=["seeder"],
                include=True,
            )
            path = "seeders/history"
            preview = await send_action(desk, path, request, desk.admin)
            confirmed = dict(request, confirmation=preview["confirmation"])
            assert (await send_action(desk, path, confirmed, desk.admin))["status"] == "registered"

            async def read_journal(grants):
                """Fetch the original day under new access rights.

                :param grants: Current directory grants for the reader.
                :returns: The single visible series and its public metadata.
                """
                credential = desk.service.store.set_access(parse_grants("operator", grants))
                response = await desk.get(
                    "seeders", headers={"Authorization": "Bearer " + credential}
                )
                return response.raise_for_status().json()

            limited = "task_execute@" + nav
            both = limited + ",task_execute@" + market
            all_refs = await read_journal(both)
            link = all_refs["groups"][0]["link"]
            entry = dict(task="seeder", target=MARKET + ".validate_prices", day="2026-11-23")
            assert link["warnings"] == link["calendar_sources"][0]["targets"] == [entry]
            assert link["calendar_sources"][0]["restricted"] and link["seeder"]["depends"]
            assert "version" not in link["calendar_sources"][0]

            private = await read_journal(limited)
            assert "validate_prices" not in json.dumps(private) and "2026-11-23" not in json.dumps(
                private
            )
            recorded = private["groups"][0]["history"][0]
            assert recorded == private["groups"][0]["link"]
            assert recorded["warnings"] == recorded["calendar_sources"] == []
            assert recorded["seeder"]["restricted"] and not recorded["seeder"].get("depends")
            assert "references" not in private

            stored = (await desk.get("seeders", headers=desk.admin)).raise_for_status().json()
            assert stored["groups"][0]["link"]["warnings"] == [entry]
            with desk.service.db as db:
                db.execute("UPDATE seed_runs SET info=json_set(info,'$.runtime_source','retired')")
            previous = await read_journal(both)
            assert "validate_prices" not in json.dumps(previous)
            assert previous["groups"][0]["link"] is None
            assert previous["groups"][0]["history"][0]["status"] == "registered"

    asyncio.run(run_scenario(tmp_path, inspect_receipts))
