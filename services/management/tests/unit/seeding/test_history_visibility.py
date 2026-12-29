"""Verify every copy of an upstream reference in a historical registration."""

import asyncio
import json
from datetime import UTC, date, datetime

from config_examples import make_change, send_action
from management_examples import open_monitor
from rpc_scenarios import run_scenario
from scenarios.template_scenario import FRIDAY, MONDAY, PRICING
from seedrail_contracts.dependency_order import iterate_targets
from seedrail_contracts.seed_batches import SeedBatch
from seedrail_contracts.task_definitions import InstanceKey, TaskSpec
from seedrail_management.management_command import parse_grants
from unit.seeding.test_seed_graph import publish_template

MARKET = 'market_close("UK")'
PRICES = MARKET + ".validate_prices"
FX = MARKET + ".fx_fix"
NAV = (
    PRICING.replace('"pricing"', '"fund_nav"')
    + """
quotes: groups.market_close(portfolio)
checked: (d) -> quotes.validate_prices(as_of_date=quotes.seeder.business_calendar.prev_bd(d))
tasks.publish_nav.argv: ["publish", portfolio]
tasks.publish_nav.depends: checked(as_of_date) & checked(as_of_date)
tasks.report_fx.argv: ["fx", portfolio]
tasks.report_fx.depends: quotes.fx_fix
"""
)


def register_prices(engine, day, scope, name):
    """Register an input using the ownership path in force on that business day.

    :param engine: Isolated Scheduler.
    :param day: Trading day of the input.
    :param scope: Folder authorized for this price feed.
    :param name: Local market task ID.
    :returns: None.
    """
    key = InstanceKey(f"{MARKET}.{name}", day)
    task = TaskSpec(key, argv=("check",), task_id=name)
    source = SeedBatch(
        1, f"{day}-{name}", day, "market_close", MARKET, "v1", (), (task,), scope=("", scope)
    )
    engine.commit_inputs(datetime.now(UTC), source)


def test_filter_historical_references(tmp_path):
    """Hide both copies of Friday's check while retaining Monday's identical task name.

    :param tmp_path: Independent desk database and Scheduler journal.
    :returns: None.
    :raises AssertionError: A restricted key, date or count escapes, or registration changes.
    """

    async def backfill_nav(wire, engine, host):
        """Compare a portfolio operator with a desk allowed to execute all tasks.

        :param wire: In-process HTTP transport.
        :param engine: Scheduler with two owners of a market task on different dates.
        :param host: Local Worker.
        :returns: None.
        :raises AssertionError: Redaction alters a visible reference or the confirmed batch.
        """
        async with open_monitor(wire) as desk:
            folder = await send_action(
                desk, "config/create_folder", make_change(name="NAV", parent_id=""), desk.admin
            )
            scope = folder["folder_id"]
            token = desk.service.store.set_access(parse_grants("nav-ops", "task_execute@" + scope))
            operator = {"Authorization": "Bearer " + token}
            await publish_template(
                desk, "market_close", PRICING.replace('"pricing"', '"market_close"')
            )
            version = await publish_template(desk, "fund_nav", NAV, scope)
            register_prices(engine, FRIDAY, "private", "validate_prices")
            register_prices(engine, MONDAY, scope, "validate_prices")
            register_prices(engine, MONDAY, scope, "fx_fix")
            register_prices(engine, date(2026, 12, 22), scope, "fx_fix")
            body = make_change(
                **version,
                day=str(MONDAY),
                parameters={"portfolio": "UK"},
                task_names=["publish_nav"],
                include=False,
            )
            path = "seeders/history"
            revision = engine.read_revision()
            other = await send_action(desk, path, body, desk.other)
            warning = dict(task="publish_nav", target=PRICES, day=str(FRIDAY))
            calendar = other["days"][0]["calendar_sources"][0]
            assert calendar["restricted"] and "version" not in calendar
            assert calendar["targets"] == other["days"][0]["warnings"] == [warning, warning]
            check = await send_action(desk, path, body, operator)
            (row,) = check["items"]
            assert row["after"]["restricted"] and row["after"]["depends"] is None
            (task,) = row["rule_effects"]["after"]["tasks"]
            assert task["restricted"] and task["conditions"] == []
            assert "validate_prices" not in json.dumps(check) and str(FRIDAY) not in json.dumps(
                check
            )
            assert check["days"][0]["warnings"] == check["days"][0]["calendar_sources"] == []

            request = dict(body, end="2026-12-22", task_names=["publish_nav", "report_fx"])
            review = await send_action(desk, path, request, operator)
            monday, tuesday = review["days"]
            assert str(FRIDAY) not in json.dumps(review)
            visible = dict(task="report_fx", target=FX, day=str(MONDAY))
            assert monday["warnings"] == monday["calendar_sources"][0]["targets"] == [visible]
            assert monday["calendar_sources"][0]["restricted"]
            allowed = dict(warning, day=str(MONDAY))
            assert (
                tuesday["warnings"]
                == tuesday["calendar_sources"][0]["targets"]
                == [allowed, allowed, dict(visible, day="2026-12-22")]
            )
            assert engine.read_revision() == revision
            confirmed = dict(request, confirmation=review["confirmation"])
            result = await send_action(desk, path, confirmed, operator)
            assert result["status"] == "registered"
            key = InstanceKey('fund_nav("UK").publish_nav', MONDAY)
            price = InstanceKey(PRICES, FRIDAY)
            assert list(iterate_targets(engine.tasks[key].spec.depends)) == [price, price]
            assert await send_action(desk, path, confirmed, operator) == result
            assert len(engine.versions[key]) == 1

    asyncio.run(run_scenario(tmp_path, backfill_nav))
