"""Run pricing and settlement side by side in a single browser profile."""

import asyncio
from unittest.mock import patch

from management_examples import open_monitor
from rpc_scenarios import run_scenario
from session_examples import PASSWORD, open_browser


def tab_headers(identity):
    """Identify one verified document independently of shared profile cookies.

    :param identity: Login or binding receipt.
    :returns: Request headers for that document.
    """
    return {"X-SeedRail-Tab": identity["tab"], "X-SeedRail-CSRF": identity["csrf"]}


async def exercise_profiles(wire, engine, host):
    """Check switch, duplicate, cross-account write, logout and reset boundaries.

    :param wire: Local transport.
    :param engine: Pricing scheduler.
    :param host: Execution node.
    :returns: None.
    """
    async with (
        open_monitor(wire) as desk,
        open_browser(desk) as browser,
        open_browser(desk) as remote,
    ):
        accounts = desk.service.sessions
        for name in ["alice", "bob"]:
            accounts.set_password(name, PASSWORD, reset=False)
        alice = dict(principal="alice", password=PASSWORD)
        bob = dict(principal="bob", password=PASSWORD)
        assert (await browser.post("session/bind")).json() == {"accounts": []}
        a = (await browser.post("session/login", json=alice)).json()
        other = (await remote.post("session/login", json=alice)).json()
        first = tab_headers(a)
        # A browser can omit Origin on same-site reads, but never the document guard.
        without_guard = {"X-SeedRail-Tab": a["tab"]}
        foreign = {**first, "Origin": "http://wrong"}
        missing = await browser.get("workers", headers=without_guard)
        unrelated = await browser.get("workers", headers=foreign)
        assert (missing.status_code, unrelated.status_code) == (403, 403)
        assert (await browser.get("session/accounts", headers=foreign)).status_code == 403
        normal = browser.build_request("GET", "workers", headers=first)
        normal.headers.pop("origin", None)
        assert (await browser.send(normal)).is_success
        second = tab_headers((await browser.post("session/bind")).json())
        assert first != second
        assert (await browser.get("workers")).status_code == 401
        assert (await browser.get("session", headers=tab_headers(other))).status_code == 401
        assert (
            await browser.post("session/bind", headers={"Origin": "http://wrong"})
        ).status_code == 403
        assert (await browser.get("workers", headers=desk.other)).status_code == 403
        assert (await desk.get("workers", headers=first)).status_code == 403
        assert (
            await browser.post("session/activity", headers={"X-SeedRail-Tab": a["tab"]})
        ).status_code == 403
        b = (await browser.post("session/login", json=bob)).json()
        assert len(browser.cookies) == 2
        names = {"accounts": ["alice", "bob"]}
        assert (await browser.get("session/accounts")).json() == names
        assert (await browser.post("session/bind")).json() == names
        copy = (await browser.post("session/bind", headers={"X-SeedRail-Tab": a["tab"]})).json()
        assert copy["principal"] == "alice" and copy["tab"] != a["tab"]
        assert copy["channel"] == a["channel"] != b["channel"]
        assert (await browser.get("session", headers=first)).json()["principal"] == "alice"
        bad = {**first, "X-SeedRail-CSRF": b["csrf"]}
        assert (await browser.get("workers", headers=bad)).status_code == 403
        assert (await browser.post("session/login", headers=bad, json=bob)).status_code == 403
        invalid = await browser.post(
            "session/login", headers=tab_headers(copy), json=dict(bob, password="wrong")
        )
        assert invalid.status_code == 401
        assert (await browser.get("session", headers=tab_headers(copy))).is_success
        switched = (await browser.post("session/login", headers=tab_headers(copy), json=bob)).json()
        assert switched["principal"] == "bob" and switched["channel"] == b["channel"]
        assert (await browser.get("session", headers=tab_headers(copy))).status_code == 401
        assert (await browser.get("session", headers=tab_headers(b))).is_success
        assert (await browser.get("workers", headers=first)).is_success
        assert (await browser.post("session/logout", headers=first)).is_success
        for headers in (first, second):
            assert (await browser.get("session", headers=headers)).status_code == 401
            assert (await browser.post("session/bind", headers=headers)).status_code == 401
        assert (await remote.get("workers", headers=tab_headers(other))).is_success
        assert (await browser.post("session/bind")).json()["principal"] == "bob"
        accounts.set_password("alice", PASSWORD + "2")
        assert (await remote.get("session", headers=tab_headers(other))).status_code == 401
        assert (await browser.get("session", headers=tab_headers(switched))).is_success
        accounts.set_enabled("bob", False)
        assert (await browser.get("session", headers=tab_headers(b))).status_code == 401
        assert (await browser.get("session/accounts")).json() == {"accounts": []}
        assert not accounts.db.execute("SELECT * FROM session_tabs").fetchall()


def test_isolate_profiles(tmp_path):
    """Keep Alice's pricing grants separate from Bob's settlement session.

    :param tmp_path: Disposable services.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_profiles))


async def exercise_activity(wire, engine, host):
    """Allow Alice to work without extending Bob's idle or absolute limit.

    :param wire: Local transport.
    :param engine: Pricing scheduler.
    :param host: Execution node.
    :returns: None.
    """
    async with open_monitor(wire) as desk, open_browser(desk) as browser:
        accounts = desk.service.sessions
        for name in ["alice", "bob"]:
            accounts.set_password(name, PASSWORD, reset=False)
        alice = dict(principal="alice", password=PASSWORD)
        bob = dict(principal="bob", password=PASSWORD)
        with patch("seedrail_management.identity.web_sessions.time.time", return_value=20) as clock:
            a = (await browser.post("session/login", json=alice)).json()
            a2 = (await browser.post("session/bind")).json()
            b = (await browser.post("session/login", json=bob)).json()
            clock.return_value = 1819
            assert (await browser.post("session/activity", headers=tab_headers(a2))).is_success
            assert (await browser.get("session", headers=tab_headers(a))).json()[
                "expires_at"
            ] == 3619
            assert (await browser.get("session", headers=tab_headers(b))).json()[
                "expires_at"
            ] == 1820
            assert (await browser.get("session/accounts")).json()["accounts"] == ["alice", "bob"]
            clock.return_value = 1820
            assert (await browser.get("session/accounts")).json()["accounts"] == ["alice"]
            assert (await browser.get("session", headers=tab_headers(b))).status_code == 401
            for minute in range(2500, 43000, 1000):
                clock.return_value = minute
                assert (await browser.post("session/activity", headers=tab_headers(a))).is_success
            clock.return_value = 43219
            b2 = (await browser.post("session/login", json=bob)).json()
            again = (
                await browser.post("session/login", headers=tab_headers(b2), json=alice)
            ).json()
            assert again["expires_at"] == 43220
            clock.return_value = 43220
            assert (await browser.get("session", headers=tab_headers(again))).status_code == 401
            assert (await browser.get("session", headers=tab_headers(a))).status_code == 401
            assert (await browser.get("session/accounts")).json()["accounts"] == ["bob"]


def test_share_activity(tmp_path):
    """Apply limits per browser account, including when a trader changes tabs.

    :param tmp_path: Temporary broker environment.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_activity))
