"""Check personal history filtering without recovering any historical secrets."""

import asyncio
import json
from functools import partial

from management_examples import open_monitor
from rpc_scenarios import run_scenario
from seedrail_management.management_command import parse_grants


def test_filter_requests(tmp_path):
    """Keep each day of a batch searchable even beyond the first hundred rows.

    :param tmp_path: Private operator database and service credentials.
    :returns: None.
    :raises AssertionError: Sorting, filtering or grant changes reveal another desk.
    """

    async def review_seeds(wire, engine, host):
        """Simulate a month of repeated desk changes followed by an access transfer.

        :param wire: Authenticated services.
        :param engine: Private Scheduler.
        :param host: Test Worker.
        :returns: None.
        :raises AssertionError: Results are paged before scope and date filters.
        """
        async with open_monitor(wire) as desk:
            db = desk.service.db
            for number in range(103):
                info = dict(
                    day="2026-02-09",
                    group="nav.FX",
                    actor="alice",
                    scope=["", "FX"],
                    created="2026-02-09T09:00:00+00:00",
                    official=number,
                    grant="never-echo",
                    parameters={"customer": "sensitive"},
                    actions=[
                        dict(
                            task="late.price",
                            choice="replaced",
                            version=2,
                            target=3,
                            state="Overdue",
                        )
                    ],
                )
                if number in (0, 1):
                    info.update(
                        day="2026-02-06" if number == 0 else "2026-02-09",
                        batch="repair",
                        request_id="repair",
                    )
                if number == 102:
                    info.update(scope=["", "other"])
                if number == 0:
                    info["actions"].append(dict(task="unrelated", scope=["", "other"]))
                db.execute(
                    "INSERT INTO seed_runs VALUES(?,?,NULL,?,?,?,NULL)",
                    (
                        f"nav-{number}",
                        "series",
                        json.dumps(info),
                        "registered" if number else "unchanged",
                        "confirmed",
                    ),
                )
            db.commit()
            desk.service.sessions.replace_grants(parse_grants("alice", "task_execute@FX"))
            history = (
                await desk.get("operations?sort=version&order=asc&limit=5&offset=100")
            ).json()
            assert history["total"] == 101 and len(history["items"]) == 1
            assert history["items"][0]["version"] == 101
            for field in (
                "target",
                "as_of_date",
                "execution_number",
                "request_id",
                "status",
                "action",
            ):
                response = await desk.get(
                    "operations", params=dict(sort=field, request_id="repair")
                )
                assert response.json()["total"] == 1 and "sensitive" not in response.text
            for args in (
                "action=cascade",
                "status=applied",
                "as_of_date=2026-02-08",
                "end=2026-02-09T09:00:00Z",
                "start=2026-02-09T09:00:01Z",
            ):
                assert (await desk.get("operations?" + args)).json()["total"] == 0
            report = await desk.get(
                "operations?q=LATE&as_of_date=2026-02-06&start=2026-02-09T09:00:00Z"
            )
            assert report.json()["total"] == 1
            row = report.json()["items"][0]
            assert row["end_day"] == "2026-02-09" and row["items"][0]["target"] == 3
            assert "never-echo" not in report.text and "unrelated" not in report.text
            assert row["status"] == "registered"
            assert (await desk.get("operations?limit=-1")).status_code == 422
            assert (await desk.get("operations", headers=desk.other)).json()["total"] == 0

    asyncio.run(run_scenario(tmp_path, review_seeds))


def test_revoke_during_correction(tmp_path):
    """Honor a correction accepted before a desk change but withhold its receipt.

    :param tmp_path: Private request history and Scheduler journal.
    :returns: None.
    :raises AssertionError: The old desk reads a result after losing access.
    """
    from rpc_examples import make_seed
    from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted

    async def restore_prices(wire, engine, host):
        """Apply the shift change between the Scheduler response and browser delivery.

        :param wire: Loopback request transport.
        :param engine: Scheduler journal with a failed market feed.
        :param host: Local execution node.
        :returns: None.
        :raises AssertionError: The desk gets protected facts or loses an accepted correction.
        """
        async with open_monitor(wire) as desk:
            engine.submit_batch("feed", make_seed(wire.root))
            engine.commit_inputs(engine.now, ExecutionStarted(1), ExecutionFinished(1, 7))
            command = dict(
                request_id="reconcile",
                key=dict(task_instance_id="quotes", as_of_date="2026-02-06"),
                expected_version=0,
                action="mark_as_success",
                expected_execution_id=1,
                expected_state="Failure",
                expected_correction=0,
                reason="Reconciled the signed exchange file.",
            )
            revoke = partial(
                desk.service.sessions.replace_grants, parse_grants("alice", "task_execute@other")
            )
            wire.after = lambda: setattr(wire, "after", revoke)
            response = await desk.post("operations", json=command)
            assert engine.executions[1].state == "ManuallySucceeded"
            assert response.status_code == 403 and "ManuallySucceeded" not in response.text
            assert (await desk.get("operations")).json()["total"] == 0
            assert (await desk.get("operations/reconcile")).status_code == 403

    asyncio.run(run_scenario(tmp_path, restore_prices))
