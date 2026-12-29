"""Verify crash recovery and time constraints through a real historical registration."""

import asyncio
from datetime import UTC, date, datetime
from unittest.mock import patch

from config_examples import send_action
from management_examples import open_monitor
from rpc_scenarios import run_scenario
from scenarios.template_scenario import PRICING
from seedrail_contracts.task_definitions import InstanceKey, TaskSpec
from seedrail_management.seeding.historical_seeds import read_publication
from seedrail_seeder.snapshot_preview import simulate_group
from unit.seeding.test_seed_service import open_prices


def test_reconcile_historical_receipts(tmp_path):
    """Distinguish an uncertain receipt from a concurrent first registration.

    :param tmp_path: Independent management database.
    :returns: None.
    :raises AssertionError: A lost response launches work twice.
    """

    async def settle_prices(wire, engine, host):
        """Interrupt confirmation after the final read or the durable mutation.

        :param wire: HTTP transport with a programmable fault boundary.
        :param engine: Live service engine.
        :param host: Shared pricing host.
        :returns: None.
        :raises AssertionError: A stale selection or invalid deadline launches a process.
        """
        async with open_monitor(wire) as desk:
            publish, first = await open_prices(desk)
            await send_action(desk, "config/publish", publish, desk.admin)
            path = "seeders/history"
            payload = dict(first, end="2026-02-09")
            endpoint = "/v1/management/history"
            prefix = "seedrail_management.seeding.historical_seeds."
            source = (
                PRICING.replace("seeder.initial_state", "tasks.prices.initial_state")
                + 'tasks.prices.not_before: at_time(as_of_date, "12:00+00:00")\n'
            )
            report = await simulate_group(
                "pricing", source, first["day"], first["parameters"], history_end=payload["end"]
            )
            with patch(prefix + "run_preview", return_value=report):
                wire.drop.add(endpoint)
                assert (await desk.post(path, json=payload)).status_code == 503
                preview = await send_action(desk, path, payload, desk.admin)
                for active_flag, sequence in [(False, 1), (True, 2)]:
                    update = dict(
                        publish,
                        active=active_flag,
                        sequence=sequence,
                        request_id=f"publish-{sequence}",
                    )
                    await send_action(desk, "config/publish", update, desk.admin)
                old = dict(payload, confirmation=preview["confirmation"])
                response = await desk.post(path, json=old, headers=desk.admin)
                assert response.status_code == 409 and not engine.tasks
                view = await send_action(desk, path, payload, desk.admin)
                confirmed = dict(payload, confirmation=view["confirmation"])
                wire.after = lambda: setattr(wire, "after", lambda: wire.drop.add(endpoint))
                uncertain = await send_action(desk, path, confirmed, desk.admin)
                assert uncertain["status"] == "pending" and uncertain["series"]
                assert len(engine.tasks) == 2
                data = (await desk.get("seeders")).json()
                rows = data["groups"][0]["history"]
                assert len(rows) == 2 and all(r["status"] == "registered" for r in rows)
                assert (await send_action(desk, path, confirmed, desk.admin))[
                    "status"
                ] == "registered"
                options = dict(payload, request_id="only-friday", deadline="2026-02-06T12:00:00Z")
                plan = await send_action(desk, path, options, desk.admin)
                friday, monday = plan["items"]
                assert monday["invalid_window"] and not friday["invalid_window"]
                guarded = dict(options, confirmation=plan["confirmation"])
                invalid = dict(guarded, selected=[monday["key"]])
                response = await desk.post(path, json=invalid, headers=desk.admin)
                assert response.status_code == 422 and response.json()["code"] == "inverted_window"
                await send_action(desk, path, dict(guarded, selected=[friday["key"]]), desk.admin)
                key = InstanceKey('pricing("UK").prices', date(2026, 2, 6))
                assert engine.tasks[key].spec.deadline == datetime(2026, 2, 6, 12, tzinfo=UTC)
                assert engine.tasks[key].task_instance_version == 1
                assert (
                    len(engine.versions[InstanceKey(key.task_instance_id, date(2026, 2, 9))]) == 1
                )
            competitor = InstanceKey('pricing("UK").prices', date(2026, 2, 10))
            later = dict(first, day="2026-02-10", request_id="racing")
            result = await simulate_group("pricing", source, later["day"], later["parameters"])
            with patch(prefix + "run_preview", return_value=result):
                current = await send_action(desk, path, later, desk.admin)
                wire.after = lambda: engine.commit_inputs(
                    datetime.now(UTC), TaskSpec(competitor, argv=("external",))
                )
                stale = dict(later, confirmation=current["confirmation"])
                reject = await desk.post(path, json=stale, headers=desk.admin)
                assert reject.status_code == 409
                assert (await send_action(desk, path, stale, desk.admin))["status"] == "rejected"
                assert engine.tasks[competitor].spec.argv == ("external",)
                active = read_publication(desk.service.store.db, "pricing")
                for values in ([active, None], [active, active, None]):
                    with patch(prefix + "read_publication", side_effect=values):
                        response = await desk.post(
                            path, json=dict(later, request_id="retired"), headers=desk.admin
                        )
                        assert (
                            response.status_code == 409
                            and response.json()["code"] == "main_changed"
                        )

    asyncio.run(run_scenario(tmp_path, settle_prices))
