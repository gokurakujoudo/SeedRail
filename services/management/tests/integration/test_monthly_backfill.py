"""Catch up a UK pricing portfolio across a calendar month and five weekends."""

import asyncio
from datetime import UTC, date, datetime, timedelta

from config_examples import make_change, send_action
from management_examples import open_monitor
from rpc_scenarios import run_scenario
from scenarios.template_scenario import PRICING
from seedrail_contracts.task_definitions import InstanceKey


def test_reconcile_november_prices(tmp_path):
    """Reconcile twenty-five business dates and selectively replace the Monday jobs.

    :param tmp_path: Private scheduler, management and Worker state.
    :returns: None.
    :raises AssertionError: A weekend, wrong date, duplicate attempt or extra Seeder is admitted.
    """

    async def backfill_month(wire, engine, host):
        """Check end-to-end publication, history, identical replacements and frozen deadlines.

        :param wire: Local HTTP transport.
        :param engine: Scheduler under test.
        :param host: Pricing Worker.
        :returns: None.
        :raises AssertionError: A held task runs or a retained day changes.
        """
        async with open_monitor(wire) as desk:
            source = PRICING.replace("seeder.initial_state", "tasks.prices.initial_state")
            source += "tasks.prices.timeout: duration(minutes=30)\ntasks.prices.retries: 2\n"
            main = await send_action(desk, "config/import", make_change(source=source), desk.admin)
            await send_action(
                desk,
                "config/publish",
                make_change(head=main["version"], active=True, sequence=0),
                desk.admin,
            )
            start = date(2026, 11, 1)
            expected = [
                start + timedelta(days=i)
                for i in range(36)
                if (start + timedelta(days=i)).weekday() < 5
            ]
            path = "seeders/history"
            request = make_change(
                version=main["version"],
                day=str(start),
                end="2026-12-06",
                parameters=dict(portfolio="UK"),
                deadline="2031-12-06T18:00:00+08:00",
            )
            preview = await send_action(desk, path, request, desk.admin)
            assert len(preview["items"]) == len(expected) == 25 and not engine.tasks
            assert [r["day"] for r in preview["items"]] == list(map(str, expected))
            registration = dict(request, confirmation=preview["confirmation"])
            receipt = await send_action(desk, path, registration, desk.admin)
            assert receipt["status"] == "registered" and len(engine.tasks) == 25
            revision = dict(request, request_id="replace-mondays")
            comparison = await send_action(desk, path, revision, desk.admin)
            assert all(r["same"] and r["state"] == "Paused" for r in comparison["items"])
            keys = [
                r["key"]
                for r, d in zip(comparison["items"], expected, strict=True)
                if d.weekday() == 0
            ]
            confirm = dict(revision, selected=keys, confirmation=comparison["confirmation"])
            updated = await send_action(desk, path, confirm, desk.admin)
            assert updated["status"] == "registered" and updated["batch"] != receipt["batch"]
            assert len(engine.tasks) == 25 and len(engine.executions) == 30
            for day in expected:
                key = InstanceKey('pricing("UK").prices', day)
                task = engine.tasks[key]
                assert task.task_instance_version == int(day.weekday() == 0)
                assert task.phase == "Paused" and task.source.as_of_date == day
                assert task.spec.argv[-1] == str(day)
                assert task.spec.deadline == datetime(2031, 12, 6, 10, tzinfo=UTC)
                assert task.spec.timeout == timedelta(minutes=30) and task.spec.retries == 2
            groups = (await desk.get("seeders")).raise_for_status().json()["groups"]
            assert len(groups) == 1 and groups[0]["link"] is None
            history = groups[0]["history"]
            assert len(history) == 50 and sum(r["status"] == "unchanged" for r in history) == 20
            assert len({(r["batch"], r["day"]) for r in history}) == 50

    asyncio.run(run_scenario(tmp_path, backfill_month))
