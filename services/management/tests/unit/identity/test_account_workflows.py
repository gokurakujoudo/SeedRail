"""Trace independent reviewers and traders sharing one local browser."""

import asyncio

import pytest
from config_examples import make_change, open_market, send_action
from management_examples import issue_header, open_monitor
from review_examples import propose_prices, reject_action
from rpc_scenarios import run_scenario
from seedrail_contracts.rpc_transport import ProtocolError
from session_examples import PASSWORD, open_browser, sign_in


def test_review_identity(tmp_path):
    """Prevent self-approval even when the reviewer has signed in alongside the author.

    :param tmp_path: Isolated template and account store.
    :returns: None.
    """

    async def review_prices():
        """Require the reviewer's own cookie, tab and CSRF value.

        :returns: None.
        """
        async with open_market(tmp_path) as desk, open_browser(desk) as client:
            sessions = desk.service.sessions
            for name in ("alice", "bob"):
                sessions.set_password(name, PASSWORD, reset=False)
            alice = await sign_in(client)
            bob = await sign_in(client, "bob")
            client.headers.pop("X-SeedRail-Tab")
            client.headers.pop("X-SeedRail-CSRF")
            client.base_url = str(client.base_url) + "config/"
            client.headers.update(
                {"X-SeedRail-Tab": alice["tab"], "X-SeedRail-CSRF": alice["csrf"]}
            )
            _, ref = await propose_prices(client)
            await reject_action(client, "approve", make_change(**ref), "author_vote")
            await reject_action(
                client,
                "approve",
                make_change(**ref),
                "invalid_csrf",
                {"X-SeedRail-Tab": bob["tab"]},
            )
            assert (await send_action(client, "review", ref))["approvals"] == []
            await send_action(
                client,
                "approve",
                make_change(**ref),
                {
                    "X-SeedRail-Tab": bob["tab"],
                    "X-SeedRail-CSRF": bob["csrf"],
                },
            )
            review = await send_action(client, "review", ref)
            assert review["approvals"] == ["bob"] and review["owner"] == "alice"

    asyncio.run(review_prices())


async def exercise_requests(wire, engine, host):
    """Apply the same request number to separate reconciliation jobs.

    :param wire: Local services.
    :param engine: Trading journal.
    :param host: Execution node.
    :returns: None.
    """
    async with open_monitor(wire) as desk, open_browser(desk) as client:
        sessions = desk.service.sessions
        issue_header(sessions.store, "bob", ["one_off_task_execute"])
        for name in ("alice", "bob"):
            sessions.set_password(name, PASSWORD, reset=False)
        a = await sign_in(client)
        b = await sign_in(client, "bob")
        alice = {"X-SeedRail-Tab": a["tab"], "X-SeedRail-CSRF": a["csrf"]}
        body = dict(
            as_of_date="2026-12-07",
            initial_state="Paused",
            argv=["alice-prices.exe"],
        )
        preview = (await client.post("temporary-tasks/preview", headers=alice, json=body)).json()
        path = "temporary-tasks/previews/" + preview["preview_id"]
        assert (await client.get(path)).status_code == 403
        assert (await client.post(path + "/confirm", json={})).status_code == 403
        receipt = (await client.post(path + "/confirm", json={}, headers=alice)).json()
        assert "alice-prices.exe" not in (await client.get(path, headers=alice)).text
        assert (await client.get("operations/" + receipt["request_id"])).status_code == 404
        preview = (
            await client.post(
                "temporary-tasks/preview", json=dict(body, argv=["bob-settlement.exe"])
            )
        ).json()
        path = "temporary-tasks/previews/" + preview["preview_id"]
        second = (await client.post(path + "/confirm", json={})).json()
        for headers, task in [(alice, receipt), ({}, second)]:
            change = dict(
                action="cancel",
                key=task["key"],
                request_id="close-before-auction",
                expected_source=engine.source,
                expected_version=0,
            )
            reply = await client.post("operations", headers=headers, json=change)
            assert reply.json()["status"] == "accepted", reply.text
        assert len(engine.tasks) == 2
        for headers, task in [(alice, receipt), ({}, second)]:
            record = await client.get("operations/close-before-auction", headers=headers)
            assert record.json()["key"] == task["key"]
        old = sessions.db.execute("SELECT * FROM sessions WHERE principal='bob'").fetchone()
        await client.post("session/logout")
        with pytest.raises(ProtocolError, match="login_changed"):
            sessions.create_binding(old, b["channel"])


def test_personal_requests(tmp_path):
    """Keep same-numbered desk requests and unpublished command previews private.

    :param tmp_path: Isolated desk.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_requests))
