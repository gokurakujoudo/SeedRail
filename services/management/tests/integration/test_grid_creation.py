"""Verify the grid against actual Management registration receipts."""

import asyncio
from datetime import UTC, date, datetime

from config_examples import make_change, send_action
from management_examples import open_monitor
from rpc_scenarios import run_scenario
from scenarios.template_scenario import PRICING
from seedrail_contracts.task_definitions import InstanceKey
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
)


def test_link_actual_creation(tmp_path):
    """Prove the Weekend handoff, excluding a protected, manually created Seeder.

    :param tmp_path: Private application database and runtime.
    :returns: None.
    """

    async def record_creation(wire, engine, host):
        """Let Friday revise Monday prices without replacing Monday's own handoff.

        :param wire: Local service network.
        :param engine: Dedicated Scheduler.
        :param host: Test market host.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            text = PRICING.replace(
                'seeder.initial_state: "Paused"',
                'tasks.prices.depends: {"task_instance_id":"exchange.open","as_of_date":as_of_date}',
            )
            main = await send_action(desk, "config/import", make_change(source=text), desk.admin)
            version = main["version"]
            await send_action(
                desk,
                "config/publish",
                make_change(head=version, active=True, sequence=0),
                desk.admin,
            )
            for day, source in (("2026-02-06", "exchange"), ("2026-02-09", "manual")):
                request = make_change(
                    day=day, version=version, parameters=dict(portfolio="UK", source=source)
                )
                await send_action(desk, "seeders/run", request, desk.admin)
            friday = engine.tasks[InstanceKey("seeder.pricing.UK", date(2026, 2, 6))]
            token = dict(friday.spec.env)["SEEDRAIL_CONTINUATION"]
            auth = {"Authorization": "Bearer " + token}
            await send_action(
                desk, "seeders/advance", dict(day="2026-02-09", execution=friday.active_id), auth
            )
            result = (await desk.get("grid?group=pricing.UK")).json()
            assert token not in str(result) and "desk." not in str(result)
            edges = [cell for cell in result["items"] if cell.get("created_by")]
            assert len(edges) == 1
            child = edges[0]
            assert child["key"] == dict(task_instance_id="pricing.UK.prices", as_of_date=day)
            assert child["version"] == 1 and not child["evidence_parents"]
            assert child["created_by"] == dict(
                key=dict(task_instance_id="seeder.pricing.UK", as_of_date="2026-02-06"),
                version=0,
                execution_id=friday.active_id,
                execution_number=1,
            )
            public = (await desk.get("grid?group=pricing.UK", headers=desk.viewer)).json()
            edge = next(row["created_by"] for row in public["items"] if row.get("created_by"))
            assert edge == dict(key=child["created_by"]["key"], version=0)
            desk.service.db.execute("DELETE FROM seed_runs")
            missing = (await desk.get("grid?group=pricing.UK")).json()
            assert not any(c.get("created_by") for c in missing["items"])

    asyncio.run(run_scenario(tmp_path, record_creation))


def test_roll_weekend_reporting(tmp_path):
    """Register a Monday report using Monday prices and the prior Friday NAV.

    :param tmp_path: Isolated journals, LCL definitions and Worker files.
    :returns: None.
    """

    async def exercise_market(wire, engine, host):
        """Advance three independent Seeders and compare the forecast to dispatch evidence.

        The loopback routes authorize and register each batch. Simulated Worker starts
        and completions let the test control one market slot between handoffs.

        :param wire: In-process services with distinct service credentials.
        :param engine: The Scheduler receiving registration and Worker reports.
        :param host: Single market execution slot.
        :returns: None.
        """
        friday = date(2026, 2, 6)
        monday = date(2026, 2, 9)
        groups = {
            "pricing": ("load", ""),
            "nav": (
                "value",
                'tasks.value.depends: {"task_instance_id":"pricing.UK.load","as_of_date":as_of_date}',
            ),
            "reports": (
                "publish",
                'tasks.publish.depends: {"rule":"ALL","children":[{"task_instance_id":"pricing.UK.load","as_of_date":as_of_date},{"task_instance_id":"nav.UK.value","as_of_date":calendars.ALL_WEEKDAYS.prev_bd(as_of_date)}]}',
            ),
        }

        def finish_market(key):
            """Confirm the dispatched market command before freeing its reservation.

            :param key: Business-day task that must hold the single Worker slot.
            :returns: Completed execution ID.
            """
            eid = engine.tasks[key].active_id
            assert engine.executions[eid].worker == "market"
            engine.commit_inputs(
                datetime.now(UTC), ExecutionStarted(eid), ExecutionFinished(eid, 0)
            )
            assert engine.tasks[key].state == "Success"
            return eid

        async with open_monitor(wire) as desk:
            for group, (task, dependency) in groups.items():
                source = PRICING.replace('"pricing"', f'"{group}"').replace(
                    "tasks.prices.", f"tasks.{task}."
                )
                source += dependency + "\n"
                main = await send_action(
                    desk, "config/import", make_change(group, source=source), desk.admin
                )
                version = main["version"]
                await send_action(
                    desk,
                    "config/publish",
                    make_change(group, head=version, active=True, sequence=0),
                    desk.admin,
                )
                request = make_change(
                    group, version=version, day=str(friday), parameters=dict(portfolio="UK")
                )
                await send_action(desk, "seeders/run", request, desk.admin)
                if group != "reports":
                    finish_market(InstanceKey(f"{group}.UK.{task}", friday))

            params = dict(anchor="reports.UK.publish", start=str(monday), end=str(monday))
            before = (await desk.get("grid", params=params)).raise_for_status().json()
            assert len(before["forecasts"]) == 2 and len(before["items"]) == 1
            report = next(f for f in before["forecasts"] if f["group"] == "reports.UK")
            assert report["parents"] == [
                dict(task_instance_id="nav.UK.value", as_of_date=str(friday)),
                dict(task_instance_id="pricing.UK.load", as_of_date=str(monday)),
            ]
            for group, (task, _) in groups.items():
                seeder = InstanceKey("seeder." + group + ".UK", friday)
                engine.commit_inputs(
                    datetime.now(UTC), TaskControl(seeder, ControlAction.MARK_AS_READY)
                )
                instance = engine.tasks[seeder]
                grant = dict(instance.spec.env)["SEEDRAIL_CONTINUATION"]
                response = await send_action(
                    desk,
                    "seeders/advance",
                    dict(day=str(monday), execution=instance.active_id),
                    {"Authorization": "Bearer " + grant},
                )
                assert response["status"] == "registered"
                origin = finish_market(seeder)
                finish_market(InstanceKey(f"{group}.UK.{task}", monday))
                history = (await desk.get("grid", params=dict(group=group + ".UK"))).json()
                new = [i for i in history["items"] if i["key"]["as_of_date"] == str(monday)]
                assert {i["task_id"] for i in new} == {task, "seeder"}
                assert all(i["created_by"]["execution_id"] == origin for i in new)
            after = (await desk.get("grid", params=params)).json()
            assert not after["forecasts"]
            published = next(i for i in after["items"] if i["key"] == report["key"])
            assert (
                published["state"] == "Success"
                and published["evidence_parents"] == report["parents"]
            )
            assert len(engine.tasks) == 12

    asyncio.run(run_scenario(tmp_path, exercise_market))
