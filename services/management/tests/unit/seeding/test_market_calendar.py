"""Check automatic continuation, fallback and inactive-group handling."""

import asyncio
from datetime import UTC, date, datetime
from unittest.mock import patch

from config_examples import send_action
from management_examples import open_monitor
from rpc_scenarios import run_scenario
from seedrail_contracts.task_definitions import InstanceKey, TaskState
from seedrail_management.config.preview_runner import run_preview
from seedrail_management.seeding.seed_registry import select_main
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
)
from unit.seeding.test_seed_service import open_prices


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
            friday = InstanceKey('pricing("UK").seeder', date(2026, 2, 6))
            monday = InstanceKey('pricing("UK").seeder', date(2026, 2, 9))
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
            db = desk.service.db
            with db:
                db.execute("UPDATE seed_runs SET info=json_set(info,'$.runtime_source','retired')")
            assert (await desk.get("seeders/preview", params=params)).status_code == 409
            with db:
                db.execute(
                    "UPDATE seed_runs SET info=json_set(info,'$.runtime_source',?)",
                    (engine.source,),
                )
            wire.drop.add("/v1/management/forecast")
            assert (await desk.get("seeders/preview", params=params)).status_code == 503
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
            grid = (await desk.get("grid", params=dict(group='pricing("UK")'))).json()
            assert (
                grid["total"] == 2
                and grid["items"][1]["offset"] is not None
                and grid["items"][0]["not_before"] is None
            )
            assert (await desk.get("grid")).status_code == 422
            assert (await desk.get("grid", params=dict(anchor='pricing("UK").prices'))).json()[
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
            with db:
                db.execute("""UPDATE seed_runs SET info=json_set(info,'$.runtime_source','retired')
                    WHERE json_extract(info,'$.reason')='existing_seeder' """)
            assert (await desk.get("seeders/preview", params=params)).status_code == 409
            with db:
                db.execute(
                    "UPDATE seed_runs SET info=json_set(info,'$.runtime_source',?)",
                    (engine.source,),
                )
            actual = (await desk.get("seeders/preview", params=params)).json()
            row = actual["items"][0]
            assert actual["kind"] == "actual"
            assert row["key"]["task_instance_id"] == 'pricing("UK").prices'
            assert result["reason"] == "existing_seeder" and result["status"] == "registered"
            assert row["status"] == "unchanged" and row["reason"] == plan["items"][0]["reason"]
            assert engine.tasks[monday].task_instance_version == 0
            prices = InstanceKey('pricing("UK").prices', monday.as_of_date)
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
            row = (await desk.get("seeders")).json()["groups"][0]
            assert row["status"] == "inactive" and row["link"]["reason"] == "inactive_group"

    asyncio.run(run_scenario(tmp_path, roll_prices))


def test_suspend_published_prices(tmp_path):
    """Disable pricing via an active main while a Friday handoff is still running.

    :param tmp_path: Isolated journals for the exchange and its Worker.
    :returns: None.
    :raises AssertionError: The desk promises a Monday Seed or records a new task.
    """

    async def disable_exchange(wire, engine, host):
        """Observe the new switch, reject manual requests and skip automatic registration.

        :param wire: Local transport.
        :param engine: Exchange scheduler.
        :param host: Connected Worker.
        :returns: None.
        :raises AssertionError: An old continuation ignores the published switch.
        """
        async with open_monitor(wire) as desk:
            publish, first = await open_prices(desk)
            await send_action(desk, "config/publish", publish, desk.admin)
            await send_action(desk, "seeders/run", first, desk.admin)
            db = desk.service.db
            source = '__LCL_VERSION__: 1\ntask_group_template_id: "pricing"\nenabled: (False)\n'
            with db:
                db.execute(
                    """INSERT INTO template_versions
                    (version,template,official,owner,source,stamp,note,updated)
                    SELECT 'halt',template,2,owner,?,'suspended',note,updated
                    FROM template_versions WHERE version=?""",
                    (source, first["version"]),
                )
                db.execute("UPDATE template_groups SET head='halt' WHERE template='pricing'")
            change = dict(publish, head="halt", sequence=1, request_id="suspend")
            await send_action(desk, "config/publish", change, desk.admin)
            snapshot = (await desk.get("seeders", headers=desk.admin)).json()
            assert snapshot["groups"][0]["status"] == "disabled"
            template = snapshot["templates"][0]
            assert template["published"] == 2 and not template["can_run"]
            assert "source" not in template
            manual = dict(first, request_id="retry", version="halt")
            response = await desk.post("seeders/run", json=manual, headers=desk.admin)
            assert response.json()["code"] == "inactive_group"
            friday = engine.tasks[InstanceKey('pricing("UK").seeder', date(2026, 2, 6))]
            token = dict(friday.spec.env)["SEEDRAIL_CONTINUATION"]
            body = dict(day="2026-02-09", execution=friday.active_id)
            auth = {"Authorization": "Bearer " + token}
            original = asyncio.to_thread

            async def restore_market(function, *args, **kwargs):
                """Republish the active feed while the interpreter checks the disabled version.

                :param function: Evaluation requested by Management.
                :param args: Positional inputs for the background worker.
                :param kwargs: Keyword inputs for the background worker.
                :returns: The original result after the operator has switched versions.
                :raises ProtocolError: The simulated publication failed.
                """
                result = await original(function, *args, **kwargs)
                if function is run_preview:
                    with db:
                        select_main(db, "pricing", "halt", True, first["version"])
                return result

            with patch("asyncio.to_thread", restore_market):
                stale = await desk.post("seeders/advance", json=body, headers=auth)
            assert stale.json()["code"] == "main_changed"
            assert not db.execute("SELECT 1 FROM continuation_skips").fetchone()
            with db:
                select_main(db, "pricing", "halt", True)
            assert (await send_action(desk, "seeders/advance", body, auth))["status"] == "disabled"
            assert len(engine.tasks) == 2

    asyncio.run(run_scenario(tmp_path, disable_exchange))
