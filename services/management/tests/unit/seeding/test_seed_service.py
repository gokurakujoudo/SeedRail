"""Check activation, effective parameter identity and manual backfills on real service routes."""

import asyncio
from datetime import UTC, date, datetime

from config_examples import make_change, send_action
from management_examples import issue_header, open_monitor
from rpc_scenarios import run_scenario
from scenarios.template_scenario import PRICING
from seedrail_contracts.task_definitions import InstanceKey, TaskState
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
)


async def open_prices(desk):
    """Install a pricing template with manual business tasks and a rolling command.

    :param desk: Isolated Management service.
    :returns: Publication control and the first business day.
    :raises httpx.HTTPStatusError: Import failed.
    """
    source = PRICING.replace("seeder.initial_state", "tasks.prices.initial_state")
    source += 'seeder.initial_state: "Paused" if source == "manual" else "Initialized"\n'
    main = await send_action(desk, "config/import", make_change(source=source), desk.admin)
    return dict(
        template="pricing", head=main["version"], active=True, sequence=0, request_id="activate"
    ), make_change(version=main["version"], day="2026-02-06", parameters=dict(portfolio="UK"))


def test_protect_market_dates(tmp_path):
    """Check manual confirmation, parameter grouping, publication rights and date isolation.

    :param tmp_path: Private application databases.
    :returns: None.
    :raises AssertionError: A denied operation runs or the wrong date changes.
    """

    async def register_days(wire, engine, host):
        """Apply two independent Fridays to the pricing desk.

        :param wire: Service transport.
        :param engine: Scheduler journal.
        :param host: Registered Worker.
        :returns: None.
        :raises AssertionError: The desk loses the exact confirmed version.
        """
        async with open_monitor(wire) as desk:
            publisher = issue_header(desk.service.store, "release", ["task_group_config_approval"])
            rights = issue_header(desk.service.store, "seed-op", ["task_execute"])
            publish, first = await open_prices(desk)
            assert (await desk.get("seeders", headers=publisher)).status_code == 403
            assert (
                await desk.post("config/publish", json=publish, headers=rights)
            ).status_code == 403
            assert (
                await desk.post("seeders/run", json=first, headers=desk.viewer)
            ).status_code == 403
            assert (await desk.post("seeders/run", json=first, headers=rights)).status_code == 409
            assert (
                await desk.post("config/publish", json=dict(publish, head="old"), headers=publisher)
            ).status_code == 409
            await send_action(desk, "config/publish", publish, publisher)
            for change in [
                dict(version="old"),
                dict(confirmation="old"),
                dict(expressions=dict(source="not_found")),
            ]:
                assert (
                    await desk.post("seeders/run", json=first | change, headers=rights)
                ).status_code >= 400
            fields = dict(template="pricing", version=first["version"])
            assert (
                await desk.get("seeders/fields", params=dict(fields, version="bad"), headers=rights)
            ).status_code == 409
            assert (
                "portfolio"
                in (await desk.get("seeders/fields", params=fields, headers=rights)).json()[
                    "parameters"
                ]
            )
            first_result = await send_action(desk, "seeders/run", first, rights)
            assert first_result["status"] == "registered", first_result
            again = await send_action(desk, "seeders/run", first, rights)
            assert again["series"] == first_result["series"] and len(engine.tasks) == 2
            assert (
                await desk.post("seeders/run", json=dict(first, include=False), headers=rights)
            ).status_code == 409
            historical = dict(
                first,
                day="2026-01-30",
                include=False,
                request_id="backfill",
                series=first_result["series"],
                parameters=dict(portfolio="UK", source="exchange"),
            )
            changed = dict(historical, parameters=dict(portfolio="US"))
            assert (await desk.post("seeders/run", json=changed, headers=rights)).json()[
                "code"
            ] == "series_changed"
            assert (await send_action(desk, "seeders/run", historical, rights))["series"] == again[
                "series"
            ]
            assert len(engine.tasks) == 3
            backfill = dict(historical, request_id="include", include=True)
            await send_action(desk, "seeders/run", backfill, rights)
            current = InstanceKey("seeder.pricing.UK", date(2026, 2, 6))
            assert len(engine.tasks) == 4 and engine.tasks[current].active_id
            from seedrail_management.management_command import parse_grants

            hidden = {
                "Authorization": "Bearer "
                + desk.service.store.set_access(parse_grants("uk", "task_execute@uk"))
            }
            assert not (await desk.get("seeders", headers=hidden)).json()["groups"]
            assert (await desk.get("seeders", headers=desk.viewer)).status_code == 403
            snapshot = (await desk.get("seeders", headers=rights)).json()
            assert len(snapshot["groups"]) == 1 and snapshot["groups"][0]["status"] == "active"
            assert snapshot["groups"][0]["link"]["day"] == first["day"]
            assert "SEEDRAIL_CONTINUATION" not in str(snapshot)
            old = engine.tasks[current]
            replacement = dict(
                first, request_id="change", parameters=dict(portfolio="UK", source="vendor")
            )
            prompt = await send_action(desk, "seeders/run", replacement, rights)
            assert prompt["status"] == "confirm" and prompt["existing"]["version"] == 0
            assert old.task_instance_version == 0
            await send_action(
                desk, "seeders/run", dict(replacement, confirmation=prompt["confirmation"]), rights
            )
            assert current in engine.switching
            selection = dict(execution_id=old.active_id, source=engine.source)
            assert (await desk.get("seeders/preview", params=selection)).json()[
                "status"
            ] == "no_receipt"
            assert (await desk.get("seeders")).json()["groups"][0]["status"] == "waiting"
            from seedrail_scheduler.domain.execution_records import ExecutionSuperseded

            engine.commit_inputs(datetime.now(UTC), ExecutionSuperseded(old.active_id))
            assert (
                old.phase == TaskState.CANCELLED
                and engine.tasks[current].task_instance_version == 1
            )
            updated = (await desk.get("seeders", headers=rights)).json()
            assert len(updated["groups"]) == 2 and updated["groups"][0]["status"] == "active"
            wire.drop.add("/v1/management/seeders")
            assert (await desk.get("seeders", headers=rights)).status_code == 503
            desk.service.db.execute("DELETE FROM seed_runs")
            assert (await desk.get("seeders/preview", params=selection)).status_code == 404

    asyncio.run(run_scenario(tmp_path, register_days))


def test_advance_market_calendar(tmp_path):
    """Preserve Monday's manual continuation while populating Monday business tasks.

    :param tmp_path: Isolated journals.
    :returns: None.
    :raises AssertionError: An automatic handoff replaces a protected command.
    """

    async def roll_prices(wire, engine, host):
        """Run the Friday continuation and enforce its fixed Worker grant.

        :param wire: Local RPC hosts.
        :param engine: Scheduler service.
        :param host: Registered pricing Worker.
        :returns: None.
        :raises AssertionError: A changed date bypasses registration safeguards.
        """
        async with open_monitor(wire) as desk:
            publish, first = await open_prices(desk)
            await send_action(desk, "config/publish", publish, desk.admin)
            await send_action(desk, "seeders/run", first, desk.admin)
            friday = InstanceKey("seeder.pricing.UK", date(2026, 2, 6))
            monday = InstanceKey("seeder.pricing.UK", date(2026, 2, 9))
            params = dict(source=engine.source, execution_id=engine.tasks[friday].active_id)
            assert (
                await desk.get("seeders/preview", params=params, headers=desk.viewer)
            ).status_code == 403
            assert (
                await desk.get("seeders/preview", params=dict(params, source="stale"))
            ).status_code == 409
            assert (
                await desk.get("seeders/preview", params=dict(params, execution_id=999))
            ).status_code == 404
            wire.drop.add("/v1/management/forecast")
            assert (await desk.get("seeders/preview", params=params)).status_code == 503
            from unittest.mock import patch

            import httpx

            with patch(
                "seedrail_management.seeding.seed_preview.send_message",
                return_value=httpx.Response(200, json=dict(source="other")),
            ):
                assert (await desk.get("seeders/preview", params=params)).status_code == 409
            for _ in range(2):
                plan = (await desk.get("seeders/preview", params=params)).json()
                assert (
                    plan["kind"] == "forecast"
                    and len(plan["items"]) == 2
                    and plan["day"] == "2026-02-09"
                )
                assert (
                    len(engine.tasks) == 2
                    and desk.service.db.execute("SELECT count(*) FROM seed_runs").fetchone()[0] == 1
                )
            grid = (await desk.get("grid", params=dict(group="pricing.UK"))).json()
            assert (
                grid["total"] == 2
                and grid["items"][1]["offset"] is not None
                and grid["items"][0]["not_before"] is None
            )
            assert (await desk.get("grid")).status_code == 422
            assert (await desk.get("grid", params=dict(anchor="pricing.UK.prices"))).json()[
                "total"
            ] == 1
            grant = dict(engine.tasks[friday].spec.env)["SEEDRAIL_CONTINUATION"]
            auth = {"Authorization": "Bearer " + grant}
            body = dict(day="2026-02-09", execution=engine.tasks[friday].active_id)
            assert (await desk.post("seeders/advance", json=body)).status_code == 403
            assert (
                await desk.post("seeders/advance", json=dict(body, day="2026-02-10"), headers=auth)
            ).status_code == 403
            await send_action(
                desk,
                "seeders/run",
                dict(
                    first,
                    day=body["day"],
                    request_id="monday",
                    parameters=dict(portfolio="UK", source="manual"),
                ),
                desk.admin,
            )

            assert (await desk.get("seeders")).json()["groups"][0]["status"] == "paused"
            plan = (await desk.get("seeders/preview", params=params)).json()
            assert plan["status"] == "existing_seeder" and len(plan["items"]) == 1
            assert plan["items"][0]["change"] == "unchanged"
            assert "paused" in plan["items"][0]["reason"]
            result = await send_action(desk, "seeders/advance", body, auth)
            actual = (await desk.get("seeders/preview", params=params)).json()
            row = actual["items"][0]
            assert actual["kind"] == "actual"
            assert row["key"]["task_instance_id"] == "pricing.UK.prices"
            assert result["reason"] == "existing_seeder" and result["status"] == "registered"
            assert row["status"] == "unchanged" and row["reason"] == plan["items"][0]["reason"]
            assert engine.tasks[monday].task_instance_version == 0
            prices = InstanceKey("pricing.UK.prices", monday.as_of_date)
            assert engine.tasks[prices].spec.argv[1] == "manual"
            assert (await send_action(desk, "seeders/advance", body, auth))[
                "status"
            ] == "registered"
            eid = engine.tasks[friday].active_id
            engine.commit_inputs(
                datetime.now(UTC), ExecutionStarted(eid), ExecutionFinished(eid, 0)
            )
            assert (await desk.post("seeders/advance", json=body, headers=auth)).status_code == 409
            engine.commit_inputs(datetime.now(UTC), TaskControl(monday, ControlAction.RESUME))
            await send_action(
                desk,
                "config/publish",
                dict(publish, active=False, sequence=1, request_id="deactivate"),
                desk.admin,
            )
            params.update(execution_id=engine.tasks[monday].active_id)
            assert (await desk.get("seeders/preview", params=params)).json()[
                "status"
            ] == "inactive_group"
            token = dict(engine.tasks[monday].spec.env)["SEEDRAIL_CONTINUATION"]
            result = await send_action(
                desk,
                "seeders/advance",
                dict(day="2026-02-10", execution=engine.tasks[monday].active_id),
                {"Authorization": "Bearer " + token},
            )
            assert (await desk.get("seeders/preview", params=params)).json()["status"] == "skipped"
            retry = await send_action(
                desk,
                "seeders/advance",
                dict(day="2026-02-10", execution=engine.tasks[monday].active_id),
                {"Authorization": "Bearer " + token},
            )
            assert retry == result
            assert result["status"] == "disabled" and len(engine.tasks) == 4
            eid = engine.tasks[monday].active_id
            engine.commit_inputs(
                datetime.now(UTC), ExecutionStarted(eid), ExecutionFinished(eid, 3)
            )
            assert engine.tasks[monday].phase == TaskState.SKIPPED
            row = (await desk.get("seeders")).json()["groups"][1]
            assert row["status"] == "inactive" and row["link"]["reason"] == "inactive_group"

    asyncio.run(run_scenario(tmp_path, roll_prices))
