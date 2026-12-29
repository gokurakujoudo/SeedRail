"""Exercise operator selections across isolated pricing and fund calendars."""

import asyncio
from datetime import date

import pytest
from config_examples import make_change, send_action
from management_examples import open_monitor
from rpc_scenarios import run_scenario
from scenarios.template_scenario import PRICING
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.task_definitions import InstanceKey
from seedrail_management.config.calendar_sources import verify_calendars
from unit.seeding.test_seed_service import open_prices


def test_select_market_tasks(tmp_path):
    """Preview only the selected dependencies and retain the previous calendar after commit.

    :param tmp_path: Private Scheduler and Management databases.
    :returns: None.
    :raises AssertionError: A stale calendar or out-of-scope operation is accepted.
    """

    async def register_marks(wire, engine, host):
        """Activate London, switch off its calendar and replay a locked portfolio.

        :param wire: Test transport.
        :param engine: Scheduler accepting the frozen registrations.
        :param host: Simulated execution node.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            publication, prices = await open_prices(desk)
            await send_action(desk, "config/publish", publication, desk.admin)
            text = (
                PRICING.replace('"pricing"', '"fund"')
                + """
quotes: groups.pricing(portfolio)
tasks.mark.argv: ["mark", source]
tasks.mark.depends: tasks.prices | quotes.prices(as_of_date=quotes.seeder.business_calendar.prev_bd(as_of_date))
"""
            )
            main = await send_action(
                desk, "config/import", make_change("fund", source=text), desk.admin
            )
            await send_action(
                desk,
                "config/publish",
                make_change("fund", head=main["version"], active=True, sequence=0),
                desk.admin,
            )
            path = "seeders/history"
            request = make_change(
                "fund",
                day="2026-12-14",
                parameters={"portfolio": "UK"},
                version=main["version"],
                task_names=["mark"],
                include=False,
            )

            async def seed_marks(body):
                """Send a selection and return the response.

                :param body: Business date, parameters and optional confirmation.
                :returns: Validated response.
                """
                return await send_action(desk, path, body, desk.admin)

            for names in ([], ["seeder"]):
                assert (
                    await desk.post(path, json=dict(request, task_names=names), headers=desk.admin)
                ).json()["code"] == "invalid_selection"
            limited = await send_action(desk, path, request, desk.other)
            upstream = limited["days"][0]["calendar_sources"][0]
            assert upstream["restricted"] and "version" not in upstream
            assert upstream["targets"][0]["day"] == "2026-12-11"
            changed = dict(
                request,
                parameters={},
                expressions={"portfolio": '"UK" if as_of_date.day == 14 else "FR"'},
                end="2026-12-15",
            )
            assert (await desk.post(path, json=changed, headers=desk.admin)).json()[
                "code"
            ] == "identity_changed"
            check = await seed_marks(request)
            day = check["days"][0]
            assert day["omitted"] == ["prices", "seeder"] and not day["target"]
            assert day["calendar_sources"][0]["version"] == prices["version"]
            assert day["warnings"][-1]["day"] == "2026-12-11" and not engine.tasks
            await send_action(
                desk,
                "config/publish",
                dict(publication, sequence=1, active=False, request_id="disable"),
                desk.admin,
            )
            with pytest.raises(ProtocolError):
                verify_calendars(desk.service.store.db, [day])
            choice = dict(request, confirmation=check["confirmation"])
            assert (await desk.post(path, json=choice, headers=desk.admin)).json()[
                "code"
            ] == "upstream_unavailable"
            link = dict(request, task_names=["seeder"], include=True, request_id="seeder-only")
            pending = await seed_marks(link)
            assert pending["days"][0]["target"] == "2026-12-15"
            await seed_marks(dict(link, confirmation=pending["confirmation"]))
            assert list(engine.tasks) == [InstanceKey('fund("UK").seeder', date(2026, 12, 14))]
            await send_action(
                desk,
                "config/publish",
                dict(publication, sequence=2, request_id="enable"),
                desk.admin,
            )
            assert (await desk.post(path, json=choice, headers=desk.admin)).json()[
                "code"
            ] == "history_changed"
            refreshed = await seed_marks(request)
            await seed_marks(dict(request, confirmation=refreshed["confirmation"]))
            assert len(engine.tasks) == 2
            journal = (await desk.get("seeders", headers=desk.other)).json()["groups"][0]
            assert journal["history"][0]["calendar_sources"][0]["restricted"]
            group = (await desk.get("seeders", headers=desk.admin)).json()["groups"][0]
            assert group["group"] == 'fund("UK")'
            original = group["history"][0]
            replay = dict(
                request,
                request_id="rerun",
                parameters={},
                origin=original["origin"],
                series=group["series"],
            )
            changed = dict(replay, parameters={"portfolio": "UK", "source": "backup"})
            assert (await desk.post(path, json=changed, headers=desk.admin)).json()[
                "code"
            ] == "series_changed"
            assert len((await seed_marks(replay))["items"]) == 1
            # Adding the missing input must not suggest the previously selected
            # valuation was deleted, or make its schedule part of the approval.
            mark_key = InstanceKey('fund("UK").mark', date(2026, 12, 14))
            initial = engine.tasks[mark_key].attempts[:]
            quotes = dict(request, request_id="prices-only", task_names=["prices"])
            partial = await seed_marks(quotes)
            assert partial["days"][0]["omitted"] == ["mark", "seeder"]
            assert [row["task"] for row in partial["items"]] == ['fund("UK").prices']
            await seed_marks(dict(quotes, confirmation=partial["confirmation"]))
            assert engine.tasks[mark_key].attempts == initial
            assert len(engine.versions[mark_key]) == 1

            # Backfilling another book without a continuation cannot break an existing link.
            other = dict(quotes, request_id="paris-fix", parameters={"portfolio": "FR"})
            proposed = await seed_marks(other)
            await seed_marks(dict(other, confirmation=proposed["confirmation"]))
            runs = (await desk.get("seeders", headers=desk.admin)).json()["groups"]
            paris = next(group for group in runs if group["group"] == 'fund("FR")')
            assert paris["link"] is None and paris["status"] == "none"
            query = "overview?start=2026-12-14&end=2026-12-14"
            assert (await desk.get(query, headers=desk.admin)).json()["seeders"]["none"] == 1

    asyncio.run(run_scenario(tmp_path, register_marks))


def test_verify_replay_origin():
    """Reject a different desk or added default and preserve large market identifiers.

    :returns: None.
    :raises AssertionError: A replay loses precision or accepts an altered group.
    """
    import json
    import sqlite3
    from contextlib import closing

    from seedrail_contracts.seed_series import identify_series
    from seedrail_management.seeding.registration_scope import bind_origin, check_series
    from seedrail_management.seeding.seed_inputs import SeedSelection

    parameters = {"portfolio": 9007199254740993, "spread": -0.0}
    group = "pricing(9007199254740993)"
    series = identify_series(group)
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE seed_runs(id TEXT,series TEXT,info TEXT)")
        db.execute(
            "INSERT INTO seed_runs VALUES(?,?,?)",
            (
                "source",
                series,
                json.dumps(dict(parameters=parameters, template="pricing", scope=["uk"])),
            ),
        )
        replay = SeedSelection(
            template="pricing",
            day=date(2026, 12, 14),
            version="new",
            origin="source",
            series=series,
            request_id="backfill",
        )
        with pytest.raises(ProtocolError):
            bind_origin(db, replay, ("us",))
        item = bind_origin(db, replay, ("uk",))
        assert item.parameters == parameters and item.parameters is not parameters
        with pytest.raises(ProtocolError):
            check_series(item, dict(group=group, parameters=dict(parameters, extra=1)))
        assert check_series(item, dict(group=group, parameters=parameters)) == series
