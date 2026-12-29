"""Verify comparison boundaries during a change to a pricing group's default feed."""

import asyncio
import json
from unittest.mock import patch

import httpx
from config_examples import send_action
from management_examples import issue_header, open_monitor
from rpc_scenarios import run_scenario
from scenarios.template_scenario import PRICING
from seedrail_management.management_command import parse_grants
from unit.seeding.test_history_context import PATH, REFERENCE
from unit.seeding.test_seed_service import open_prices


def test_review_history_sources(tmp_path):
    """Distinguish a newly activated main from a more recent main awaiting activation.

    :param tmp_path: Independent authorization, publication and runtime journals.
    :returns: None.
    :raises AssertionError: A new default replaces the previous values of a locked run.
    """

    async def review_feed(wire, engine, host):
        """Activate a new default for Monday while preserving Friday's historical inputs.

        :param wire: Authenticated service link.
        :param engine: Pricing runtime.
        :param host: Market Worker.
        :returns: None.
        :raises AssertionError: Preview or confirmation uses a version other than the active one.
        """
        async with open_monitor(wire) as desk:
            publish, inputs = await open_prices(desk)
            await send_action(desk, "config/publish", publish, desk.admin)
            await send_action(desk, "seeders/run", dict(inputs, include=False))
            group = (await desk.get("seeders")).json()["groups"][0]
            query = dict(inputs, request_id="monday", end="2026-02-09")
            first = await send_action(desk, PATH, query)
            db = desk.service.db
            with db:
                for version in [2, 3]:
                    source = PRICING.replace('"exchange"', f'"source-{version}"')
                    source = source.replace("calendars.ALL_WEEKDAYS", "calendars.ALL_DAYS")
                    db.execute(
                        """INSERT INTO template_versions
                        (version,template,official,owner,source,stamp,note,updated)
                        SELECT ?,template,?,owner,?,?,note,updated
                        FROM template_versions WHERE version=?""",
                        (f"feed-{version}", version, source, f"stamp-{version}", inputs["version"]),
                    )
                db.execute("UPDATE template_groups SET head='feed-3' WHERE template='pricing'")
            update = dict(
                publish, version="feed-2", head="feed-3", sequence=1, request_id="publish-2"
            )
            await send_action(desk, "config/publish", update, desk.admin)
            template = (await desk.get("seeders")).json()["templates"][0]
            assert (template["official"], template["published"], template["sequence"]) == (3, 2, 2)
            stale = dict(query, confirmation=first["confirmation"])
            assert (await desk.post(PATH, json=stale)).json()["code"] == "main_changed"
            revised = dict(query, version="feed-2", request_id="latest")
            second = await send_action(desk, PATH, revised, {REFERENCE: first["reference"]})
            assert second["context"]["official"] == 2
            assert second["changes"] == dict(
                official=1,
                sequence=1,
                days=[
                    dict(day="2026-02-06", parameters="changed"),
                    dict(day="2026-02-07", parameters="unknown"),
                    dict(day="2026-02-08", parameters="unknown"),
                    dict(day="2026-02-09", parameters="changed"),
                ],
                stops_added=[],
                stops_removed=[],
            )
            assert "exchange" not in json.dumps(second["changes"])
            assert json.loads(second["days"][0]["parameter_text"])["source"] == "source-2"
            locked = dict(
                revised, origin=group["history"][0]["origin"], series=group["series"], parameters={}
            )
            exact = await send_action(desk, PATH, locked, {REFERENCE: second["reference"]})
            assert exact["changes"] is None and exact["context"] == dict(
                origin_day=inputs["day"], origin_official=1, official=2, sequence=2
            )
            assert json.loads(exact["days"][0]["parameter_text"])["source"] == "exchange"
            assert len(engine.tasks) == 1

    asyncio.run(run_scenario(tmp_path, review_feed))


def test_restrict_comparison_evidence(tmp_path, monkeypatch):
    """Allow a new date while withholding an old day whose scope cannot be verified.

    :param tmp_path: Isolated ledgers.
    :param monkeypatch: Replay two genuine observations at a changed authorization boundary.
    :returns: None.
    :raises AssertionError: A previous summary survives loss of a key or its permissions.
    """

    async def review_holidays(wire, engine, host):
        """Check a two-day observation against evolving calendar and runtime answers.

        :param wire: Scheduler and its peer.
        :param engine: Empty pricing database.
        :param host: Available Worker.
        :returns: None.
        :raises AssertionError: The old date or count can still be inferred.
        """
        async with open_monitor(wire) as desk:
            publish, inputs = await open_prices(desk)
            await send_action(desk, "config/publish", publish, desk.admin)
            options = dict(inputs, end="2026-02-09")
            service = desk.service.seed_service
            observe = service.send_history
            data = await send_action(desk, PATH, options)
            ref = data["reference"]
            for kind in ("source", "scope", "key"):

                async def observe_change(proposal, boundary=kind):
                    """Simulate a transfer of one previously visible task.

                    :param proposal: Candidate weekdays.
                    :param boundary: Evidence to change after the prior comparison.
                    :returns: New observation after the ownership change.
                    """
                    result = await observe(proposal)
                    if boundary == "scope":
                        result["items"][0]["origin_scope"] = ["", "other"]
                    elif boundary == "key":
                        result["items"].pop()
                    else:
                        result["source"] = "another-library"
                    return result

                with monkeypatch.context() as change:
                    change.setattr(service, "send_history", observe_change)
                    changed = await send_action(desk, PATH, options, {REFERENCE: ref})
                    assert changed["changes"] is None
                    ref = changed["reference"]
                current = await send_action(desk, PATH, options, {REFERENCE: ref})
                if kind == "key":
                    assert current["changes"]["days"][1]["parameters"] == "same"
                else:
                    assert current["changes"] is None
                ref = current["reference"]
            assert not engine.tasks

    asyncio.run(run_scenario(tmp_path, review_holidays))


def test_refuse_switched_receipt(tmp_path):
    """Reject apparently registered results submitted by a different runtime.

    :param tmp_path: One market journal and a private Worker.
    :returns: None.
    :raises AssertionError: Reading an unverified result updates the durable registration.
    """

    async def compare_receipts(wire, engine, host):
        """Lose the actual write reply and first receive a reply from another database.

        :param wire: Local router.
        :param engine: Original Scheduler.
        :param host: Original Worker.
        :returns: None.
        :raises AssertionError: A foreign result marks the old registration complete.
        """
        async with open_monitor(wire) as desk:
            publish, inputs = await open_prices(desk)
            await send_action(desk, "config/publish", publish, desk.admin)
            review = await send_action(desk, PATH, inputs)
            endpoint = "/v1/management/history"
            wire.after = lambda: setattr(wire, "after", lambda: wire.drop.add(endpoint))
            confirmation = dict(inputs, confirmation=review["confirmation"])
            assert (await send_action(desk, PATH, confirmation))["status"] == "pending"
            observed = engine.read_revision()
            reply = httpx.Response(
                200, json=dict(source="elsewhere", items=[dict(status="rejected")])
            )
            query = dict(request_id=inputs["request_id"])
            denied = issue_header(desk.service.store, "alice", ["task_view"])
            with patch("seedrail_management.seeding.seed_delivery.send_message") as read:
                result = await desk.get("operations", params=query, headers=denied)
                assert result.json()["items"] == []
                read.assert_not_awaited()
            desk.headers.update(issue_header(desk.service.store, "alice", ["task_execute"]))
            with patch(
                "seedrail_management.seeding.seed_delivery.send_message", return_value=reply
            ):
                data = (await desk.get("operations", params=query)).json()
                assert data["items"][0]["status"] == "pending"
            number = desk.service.db.execute("SELECT id FROM seed_runs").fetchone()[0]
            with patch(
                "seedrail_management.seeding.seed_delivery.send_message",
                return_value=httpx.Response(200, json=[]),
            ):
                assert (await desk.get("operations", params=query)).json()["items"][0][
                    "status"
                ] == "pending"
            (row,) = engine.read_receipts("desk." + number)
            for invalid in (
                [],
                [row, row],
                [None],
                [dict(row, submission_id="desk.other")],
                [dict(row, seed_id="other")],
                [dict(row, status="unverified")],
                [dict(row, status="unchanged")],
                [dict(row, status="replaced")],
                [dict(row, task_instance_version=8)],
                [dict(row, key=None)],
                [dict(row, key=dict(row["key"], as_of_date="2027-01-04"))],
                [dict(row, key=dict(row["key"], task_instance_id="other"))],
            ):
                unverified = httpx.Response(200, json=dict(source=engine.source, items=invalid))
                with patch(
                    "seedrail_management.seeding.seed_delivery.send_message",
                    return_value=unverified,
                ):
                    data = (await desk.get("operations", params=query)).json()
                    assert data["items"][0]["status"] == "pending", invalid
            observed_waiting = asyncio.Event()
            receive_late = asyncio.Event()

            async def delay_poll(*args):
                """Release the first waiting observation only after a newer receipt is visible.

                :param args: Read-only transport arguments.
                :returns: Earlier Scheduler fact for the same submission.
                :raises AssertionError: A receipt read tries to send a document.
                """
                assert args[-1] is None
                observed_waiting.set()
                await receive_late.wait()
                return httpx.Response(
                    200,
                    json=dict(source=engine.source, items=[dict(row, status="waiting_for_stop")]),
                )

            async with asyncio.timeout(10):
                with patch(
                    "seedrail_management.seeding.seed_delivery.send_message", side_effect=delay_poll
                ):
                    late = asyncio.create_task(desk.get("operations", params=query))
                    await observed_waiting.wait()
                data = (await desk.get("operations", params=query)).json()
                receive_late.set()
                assert data["items"][0]["status"] == "registered"
                assert (await late).json()["items"][0]["status"] == "registered"
            assert engine.read_revision() == observed and len(engine.tasks) == 1

    asyncio.run(run_scenario(tmp_path, compare_receipts))


def test_revoke_history_after_write(tmp_path):
    """Hide an accepted registration until the caller has regained access.

    :param tmp_path: Private registration and scheduler journals.
    :returns: None.
    """

    async def deliver_once(wire, engine, host):
        """Revoke execution rights after the last comparison and before delivery returns.

        :param wire: Local RPC router.
        :param engine: Original scheduler.
        :param host: Single market worker.
        :returns: None.
        :raises AssertionError: The reply leaks a batch or a retry repeats the registration.
        """
        async with open_monitor(wire) as desk:
            publish, inputs = await open_prices(desk)
            await send_action(desk, "config/publish", publish, desk.admin)
            review = await send_action(desk, PATH, inputs)
            confirmation = dict(inputs, confirmation=review["confirmation"])
            grant = desk.service.sessions.replace_grants
            wire.after = lambda: setattr(
                wire, "after", lambda: grant(parse_grants("alice", "task_view"))
            )
            denied = await desk.post(PATH, json=confirmation)
            assert denied.status_code == 403 and denied.json()["code"] == "grants_changed"
            assert not {"series", "batch", "items"}.intersection(denied.json())
            assert len(engine.executions) == 1
            observed = engine.read_revision()
            grant(parse_grants("alice", "task_execute"))
            query = dict(request_id=inputs["request_id"])
            (item,) = (await desk.get("operations", params=query)).json()["items"]
            assert item["status"] == "registered" and item["kind"] == "seed"
            assert (await send_action(desk, PATH, confirmation))["status"] == "registered"
            assert observed == engine.read_revision()

    asyncio.run(run_scenario(tmp_path, deliver_once))
