"""Project the next trading dates without dispatching a Seeder."""

import asyncio
from dataclasses import replace
from datetime import UTC, date, datetime
from functools import partial

from config_examples import make_change, send_action
from management_examples import open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from scenarios.template_scenario import PRICING, make_request
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.task_definitions import InstanceKey, TaskState
from seedrail_management.management_command import parse_grants
from seedrail_management.monitor.grid_forecast import append_dates
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
)
from seedrail_seeder.task_templates import preview_seed


def fail_preview(*args, outcome):
    """Emulate a failed preview without dispatching a command.

    :param args: Captured read-only request.
    :param outcome: Failure scenario for this request.
    :returns: Invalid-expression marker.
    :raises ProtocolError: The simulated interpreter timed out.
    """
    if outcome == "preview_timeout":
        raise ProtocolError(outcome, 503)
    return {"error": outcome}


def test_distinguish_missing_logs(tmp_path):
    """Stop polling a simulated job when the Worker never received it.

    :param tmp_path: Private application storage.
    :returns: None.
    """

    async def miss_report(wire, engine, host):
        """Inject completion without opening any local command files.

        :param wire: Isolated HTTP channels.
        :param engine: Scheduler journal.
        :param host: Registered market host.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            seed = make_seed(wire.root)
            engine.submit_batch("prices", seed)
            eid = engine.tasks[seed.tasks[0].key].active_id
            engine.commit_inputs(
                datetime.now(UTC), ExecutionStarted(eid), ExecutionFinished(eid, 0)
            )
            for stream in ("stdout", "stderr"):
                res = await desk.get(f"executions/{eid}/logs?stream={stream}")
                assert (res.status_code, res.json()["code"]) == (404, "worker_record_missing")
            query = dict(group="prices.A", center="2026-02-06", center_id="quotes")
            result = (await desk.get("grid", params=query)).json()
            assert result["range_start"] == "2026-01-30"
            assert result["range_end"] == "2026-02-13"
            # Offline checks registered as standalone commands have no group or calendar.
            check = replace(
                seed.tasks[0],
                key=InstanceKey("reconcile", date(2026, 2, 7)),
                task_id="reconcile",
                initial_state=TaskState.PAUSED,
            )
            engine.commit_inputs(datetime.now(UTC), check)
            standalone = dict(anchor="reconcile", center_id="reconcile", center="2026-02-07")
            report = (await desk.get("grid", params=standalone)).json()
            assert report["range_start"] == "2026-02-02" and report["range_end"] == "2026-02-13"
            assert report["total"] == 1 and not report["forecasts"]
            for change in [dict(center_id=""), dict(anchor="wrong", group=""), dict(group="wrong")]:
                assert (await desk.get("grid", params=query | change)).status_code in (404, 422)

    asyncio.run(run_scenario(tmp_path, miss_report))


async def activate_pricing(desk, template):
    """Publish the UK pricing calendar for forward estimates.

    :param desk: Local monitor session.
    :param template: A market template from the test data.
    :returns: None.
    :raises AssertionError: The configuration cannot be activated.
    """
    main = await send_action(desk, "config/import", make_change(source=template), desk.admin)
    await send_action(
        desk,
        "config/publish",
        dict(
            template="pricing", head=main["version"], active=True, sequence=0, request_id="activate"
        ),
        desk.admin,
    )


def test_trace_manual_backfill(tmp_path):
    """Exclude Monday's prices but still forecast its missing Seeder and all of Tuesday.

    :param tmp_path: Private application storage.
    :returns: None.
    """

    async def fill_market(wire, engine, host):
        """Backfill a business day without creating the corresponding Seeder.

        :param wire: Isolated HTTP channels.
        :param engine: Scheduler journal.
        :param host: Registered market host.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            await activate_pricing(desk, PRICING)
            for d in (6, 9):
                batch = await preview_seed(
                    make_request(wire.root, PRICING, date(2026, 2, d), portfolio="UK")
                )
                if d == 9:
                    batch = replace(
                        batch, tasks=tuple(t for t in batch.tasks if t.task_id != "seeder")
                    )
                engine.submit_batch(f"close-{d}", batch)
            query = dict(group='pricing("UK")', end="2026-02-10", limit=6)
            result = (await desk.get("grid", params=query)).json()
            assert result["total"] == 3 and not result["forecasts_truncated"]
            plans = (await desk.get("grid", params=query | dict(part="plan"))).json()
            assert plans["forecasts"] == result["forecasts"] and not plans["items"]
            assert sorted(
                (f["key"]["as_of_date"], f["key"]["task_instance_id"]) for f in result["forecasts"]
            ) == [
                ("2026-02-09", 'pricing("UK").seeder'),
                ("2026-02-10", 'pricing("UK").prices'),
                ("2026-02-10", 'pricing("UK").seeder'),
            ]

    asyncio.run(run_scenario(tmp_path, fill_market))


def test_preview_business_range(tmp_path, monkeypatch):
    """Keep cancellation and a failed rerun separate from real future cells.

    :param tmp_path: Private application storage.
    :param monkeypatch: Simulated template read failures and publication races.
    :returns: None.
    """

    async def preview_market(wire, engine, host):
        """Trace a Friday handoff with a materialized Tuesday override.

        :param wire: Isolated HTTP channels.
        :param engine: Scheduler journal.
        :param host: Registered market host.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            day = date(2026, 2, 6)
            template = PRICING.replace(
                'seeder.initial_state: "Paused"', 'tasks.prices.initial_state: "Paused"'
            )
            seed = await preview_seed(make_request(wire.root, template, day, portfolio="UK"))
            engine.submit_batch(
                "close",
                replace(
                    seed,
                    tasks=tuple(replace(t, initial_state=TaskState.PAUSED) for t in seed.tasks),
                ),
            )
            seeder = next(t.key for t in seed.tasks if t.task_id == "seeder")
            query = dict(group='pricing("UK")', center=str(day), center_id='pricing("UK").prices')
            assert not (await desk.get("grid", params=query)).json()["forecasts"]
            archive = (await desk.get('grid?group=pricing("UK")&end=2026-02-08')).json()
            assert archive["total"] == 2 and not archive["forecasts"]
            await activate_pricing(desk, template)
            limited = (await desk.get("grid", params=query | dict(limit=3))).json()
            assert limited["forecasts_truncated"] and len(limited["forecasts"]) == 1
            assert limited["forecasts"][0]["blocked"] == "Paused"
            engine.commit_inputs(datetime.now(UTC), TaskControl(seeder, ControlAction.CANCEL))
            before = engine.read_revision()
            result = (await desk.get("grid", params=query, headers=desk.viewer)).json()
            assert result["range_start"] == "2026-01-30" and result["range_end"] == "2026-02-13"
            assert len(result["forecasts"]) == 10 and result["total"] == 2
            first = result["forecasts"][0]
            assert first["key"]["as_of_date"] == "2026-02-09" and not first["projected"]
            assert first["seeder"] == dict(
                task_instance_id='pricing("UK").seeder', as_of_date="2026-02-06"
            )
            assert first["expected_at"].startswith("2026-02-06T18:00")
            assert first["blocked"] == "Cancelled"
            assert result["forecasts"][-1]["projected"]
            assert result["forecasts"][-1]["blocked_by"] == first["seeder"]
            assert "exchange" not in str(result) and "argv" not in str(result)
            assert engine.read_revision() == before and len(engine.tasks) == 2
            future = dict(anchor='pricing("UK").prices', start="2026-02-09", end="2026-02-10")
            result = (await desk.get("grid", params=future)).json()
            assert not result["items"] and [row["blocked"] for row in result["forecasts"]] == [
                "Cancelled",
                "Cancelled",
            ]
            engine.commit_inputs(datetime.now(UTC), TaskControl(seeder, ControlAction.FORCE_RERUN))
            rerun = engine.tasks[seeder].active_id
            engine.commit_inputs(
                datetime.now(UTC), ExecutionStarted(rerun), ExecutionFinished(rerun, 2)
            )
            assert engine.tasks[seeder].state == TaskState.FAILURE
            failed = (await desk.get("grid", params=query)).json()
            assert failed["forecasts"][0]["blocked"] == "Failure"
            override = await preview_seed(
                make_request(wire.root, template, date(2026, 2, 10), portfolio="UK")
            )
            engine.submit_batch("new-day", override)
            next_day = dict(group='pricing("UK")', start="2026-02-11", end="2026-02-11")
            narrow = (await desk.get("grid", params=next_day)).json()
            assert not narrow["items"] and len(narrow["forecasts"]) == 2
            assert all(f["seeder"]["as_of_date"] == "2026-02-10" for f in narrow["forecasts"])
            grants = parse_grants("other-desk", "task_view@bonds")
            headers = {"Authorization": "Bearer " + desk.service.store.set_access(grants)}
            denied = (await desk.get("grid", params=next_day, headers=headers)).json()
            assert not denied["items"] and not denied["forecasts"] and "handoffs" not in denied
            result = (await desk.get("grid", params=query)).json()
            assert len(result["forecasts"]) == 8
            wed = next(
                row for row in result["forecasts"] if row["key"]["as_of_date"] == "2026-02-11"
            )
            assert wed["seeder"]["as_of_date"] == "2026-02-10" and wed["blocked"] is None
            new = next(t.key for t in override.tasks if t.task_id == "seeder")
            eid = engine.tasks[new].active_id
            engine.commit_inputs(
                datetime.now(UTC), ExecutionStarted(eid), ExecutionFinished(eid, 2)
            )
            result = (
                await desk.get(
                    "grid",
                    params=dict(
                        anchor='pricing("UK").prices',
                        center_id='pricing("UK").prices',
                        center="2026-02-10",
                    ),
                )
            ).json()
            assert result["forecasts"][-1]["blocked"] == "Failure"
            empty = (await desk.get("grid?anchor=not_here&end=2026-02-15")).json()
            assert empty["forecasts"] == []
            for outcome in ("preview_timeout", "invalid_expression"):
                monkeypatch.setattr(
                    "seedrail_management.monitor.grid_forecast.project_interval",
                    partial(fail_preview, outcome=outcome),
                )
                response = (await desk.get("grid", params=query)).json()
                assert response["forecasts_truncated"] and not response["forecasts"]
                assert response["total"] == 4 and "handoffs" not in response
            assert not any(t["key"]["as_of_date"] == "2026-02-10" for t in result["forecasts"])

    asyncio.run(run_scenario(tmp_path, preview_market))


def test_advance_suspended_handoff():
    """Carry an obstruction through an invisible weekend without inventing a new group.

    :returns: None.
    """
    plan = dict(
        group='pricing("UK")',
        seeder={"task_instance_id": 'pricing("UK").seeder', "as_of_date": "2026-02-06"},
        expected_at="2026-02-10T12:00:00Z",
        blocked=None,
        rows=[],
        registered={},
    )
    first = dict(
        group='pricing("UK")',
        day="2026-02-09",
        names=["prices"],
        seeder='pricing("UK").seeder',
        not_before="2026-02-09T18:00:00Z",
        paused=True,
        skipped=False,
    )
    second = dict(first, day="2026-02-10", not_before="2026-02-10T13:00:00Z")
    for skipped in [False, True]:
        rows = []
        append_dates(
            rows,
            plan,
            [dict(first, skipped=skipped), second, dict(first, group="pricing.EU")],
            "2026-02-10",
        )
        assert len(rows) == 1 and rows[0]["projected"]
        assert rows[0]["blocked"] == ("Skipped" if skipped else "Paused")
        assert rows[0]["expected_at"] == plan["expected_at"]
        assert rows[0]["blocked_by"]["as_of_date"] == "2026-02-09"
