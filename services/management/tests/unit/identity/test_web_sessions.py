"""Protect a shared desk during a change of shift."""

import asyncio

import httpx
from management_examples import open_monitor
from rpc_scenarios import run_scenario

ORIGIN = "http://127.0.0.1:8888"
PASSWORD = "A protected test password"


def open_browser(desk):
    """Use a browser cookie jar without an automation credential.

    :param desk: Running local Management client.
    :returns: Client bound to the approved browser origin.
    """
    return httpx.AsyncClient(
        base_url=ORIGIN + "/v1/",
        headers={"Origin": ORIGIN},
        transport=httpx.ASGITransport(app=desk.service.app),
    )


async def sign_in(browser, name="alice", password=PASSWORD):
    """Open the operator's session and retain the session-bound header.

    :param browser: Isolated browser profile.
    :param name: Stable principal.
    :param password: Private password.
    :returns: Session metadata.
    """
    reply = await browser.post("session/login", json=dict(principal=name, password=password))
    assert reply.status_code == 200, reply.text
    info = reply.json()
    browser.headers["X-SeedRail-CSRF"] = info["csrf"]
    return info


async def exercise_sessions(wire, engine, host):
    """Keep the reconciliation script running through a password rotation.

    :param wire: Isolated service network.
    :param engine: Pricing journal.
    :param host: Market Worker.
    :returns: None.
    """
    async with open_monitor(wire) as desk, open_browser(desk) as a, open_browser(desk) as b:
        assert (await a.get("session")).status_code == 401
        sessions = desk.service.sessions
        from management_examples import issue_header

        sessions.set_password("alice", PASSWORD)
        info = await sign_in(a)
        assert info["must_change"] and info["principal"] == "alice"
        assert (await a.get("workers")).status_code == 403
        await sign_in(b)
        change = dict(current_password=PASSWORD, new_password=PASSWORD + "2")
        from unittest.mock import patch

        with patch.object(sessions, "verify_password", return_value="replaced"):
            obsolete = await a.post("account/password", json=change)
            assert obsolete.status_code == 401 and obsolete.json()["code"] == "login_changed"
        assert (await a.post("account/password", json=change)).is_success
        assert (await b.get("session")).status_code == 401
        assert (await a.get("session")).status_code == 401
        assert (await desk.get("workers")).is_success
        assert not (await sign_in(a, password=PASSWORD + "2"))["must_change"]
        assert (await a.get("workers")).is_success
        issue_header(sessions.store, "alice", [])
        assert (await desk.get("workers")).status_code == 401
        assert (await a.get("workers")).is_success
        desk.headers.update(issue_header(sessions.store, "alice", ["view"]))
        assert (await a.get("session")).json()["rights"] == ["view"]
        sessions.set_password("alice", PASSWORD)
        assert (await a.get("session")).status_code == 401
        assert (await desk.get("workers")).is_success
        await sign_in(a)
        sessions.set_enabled("alice", False)
        assert (await a.get("session")).status_code == 401
        assert (await desk.get("workers")).status_code == 401
        sessions.set_enabled("alice", True)
        assert (await desk.get("workers")).status_code == 401
        assert PASSWORD not in str(list(desk.service.db.iterdump()))


def test_rotate_password(tmp_path):
    """Keep machine credentials independent of interactive logins.

    :param tmp_path: Disposable services.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_sessions))


async def exercise_expiry(wire, engine, host):
    """Lock the unattended valuation screen without extending it through polls.

    :param wire: Local services.
    :param engine: Recovered Scheduler.
    :param host: Execution node.
    :returns: None.
    """
    from unittest.mock import patch

    import pytest
    from seedrail_contracts.rpc_transport import ProtocolError
    from seedrail_management.identity.access_store import DeskIdentity

    async with open_monitor(wire) as desk, open_browser(desk) as a:
        sessions = desk.service.sessions
        with pytest.raises(ProtocolError, match="unknown_principal"):
            sessions.set_enabled("unknown", True)
        with pytest.raises(ProtocolError, match="unknown_principal"):
            sessions.replace_grants(DeskIdentity(principal="missing", rights=[]))
        with pytest.raises(ProtocolError, match="password_length"):
            sessions.set_password("alice", "bad")
        sessions.set_password("alice", PASSWORD, reset=False)
        assert (
            await a.post("session/login", json={}, headers={"Origin": "http://other"})
        ).status_code == 403
        for name in ("missing", "alice"):
            for i in range(6):
                result = await a.post("session/login", json=dict(principal=name, password="no"))
                assert result.status_code == (401 if i < 5 else 429)
        sessions.set_password("alice", PASSWORD, reset=False)
        with patch.object(sessions, "verify_password", return_value="prior"):
            assert (
                await a.post("session/login", json=dict(principal="alice", password=PASSWORD))
            ).status_code == 401
        with patch(
            "seedrail_management.identity.web_sessions.time.time", return_value=1000
        ) as clock:
            info = await sign_in(a)
            assert (await a.get("session", headers=desk.viewer)).status_code == 403
            assert (await a.get("session", headers={"X-SeedRail-CSRF": "stale"})).status_code == 403
            assert (
                await a.post("session/activity", headers={"X-SeedRail-CSRF": "stale"})
            ).status_code == 403
            assert (
                await a.post(
                    "account/password", json=dict(current_password=PASSWORD, new_password=PASSWORD)
                )
            ).status_code == 422
            clock.return_value = 2799
            assert (await a.get("session")).json()["expires_at"] == info["expires_at"] == 2800
            clock.return_value = 2800
            assert (await a.get("session")).json()["code"] == "session_expired"
            await sign_in(a)
            for instant in range(3800, 46000, 1000):
                clock.return_value = instant
                assert (await a.post("session/activity")).is_success
            assert (await a.get("session")).json()["expires_at"] == 46000
            clock.return_value = 46000
            assert (await a.get("session")).status_code == 401
            await sign_in(a)
            assert (await a.post("session/logout")).is_success
            assert (await a.get("session")).status_code == 401
        sessions.set_enabled("alice", False)
        with pytest.raises(ProtocolError, match="account_disabled"):
            sessions.store.set_access(DeskIdentity(principal="alice", rights=["view"]))


def test_idle_limits(tmp_path):
    """Check both deadline boundaries and ambiguous browser credentials.

    :param tmp_path: Disposable services.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_expiry))


async def exercise_grants(wire, engine, host):
    """Remove operation rights while an attempt is being authorized.

    :param wire: Controlled HTTP network.
    :param engine: Business journal.
    :param host: Active Worker.
    :returns: None.
    :raises ProtocolError: The simulated Scheduler drops delivery before accepting the request.
    """
    from unittest.mock import patch

    from seedrail_contracts.rpc_transport import ProtocolError
    from seedrail_management.identity.access_store import DeskIdentity

    async with open_monitor(wire) as desk, open_browser(desk) as a:
        sessions = desk.service.sessions
        sessions.set_password("alice", PASSWORD, reset=False)
        await sign_in(a)
        cancel = dict(
            action="cancel",
            request_id="cancel",
            key=dict(task_instance_id="quotes", as_of_date="2026-02-06"),
            expected_version=0,
        )
        assert (await a.post("operations", json=cancel)).json()["code"] == "missing_source"
        assert (await a.post("temporary-tasks", json={})).status_code == 422
        assert (
            await a.post("operations/absent/reconfirm", json={"admin": True})
        ).status_code == 422
        assert (await a.post("operations/absent/reconfirm", json={})).status_code == 404
        cancel["expected_source"] = engine.source

        def reduce_grants():
            """Withdraw approval to operate.

            :returns: None.
            """
            sessions.replace_grants(DeskIdentity(principal="alice", rights=["view"]))

        wire.after = reduce_grants
        assert (await a.post("operations", json=cancel)).json()["code"] == "grants_changed"
        sessions.replace_grants(DeskIdentity(principal="alice", rights=["admin"]))
        wire.after = reduce_grants
        assert (await a.get("workers")).status_code == 403
        assert (await desk.get("workers")).is_success
        sessions.replace_grants(DeskIdentity(principal="alice", rights=["admin"]))
        original = desk.service.call_scheduler

        async def lose_request(path, command=None):
            """Withhold a write before acceptance.

            :param path: Service resource.
            :param command: Optional mutation.
            :returns: Private service response.
            :raises ProtocolError: Scheduler unreachable.
            """
            if command:
                raise ProtocolError("unavailable", 503)
            return await original(path)

        with patch.object(desk.service, "call_scheduler", side_effect=lose_request):
            assert (await a.post("operations", json=cancel)).json()["status"] == "pending_lookup"

        def delay_change():
            """Revoke access while looking up a prior command.

            :returns: None.
            """
            wire.after = reduce_grants

        wire.after = delay_change
        assert (await a.post("operations/cancel/reconfirm", json={})).status_code == 403
        assert not engine.tasks


def test_recheck_grants(tmp_path):
    """Prevent a stale administrator view from executing or reading.

    :param tmp_path: Private journal.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_grants))
