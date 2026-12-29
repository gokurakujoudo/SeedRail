"""Separate web passwords, automation tokens and grants over an account's lifetime."""

import asyncio

from config_examples import send_action
from grant_examples import read_account, review_grants, save_grants
from management_examples import issue_header, open_monitor
from rpc_scenarios import run_scenario
from session_examples import PASSWORD, open_browser, sign_in


def test_preserve_credentials(tmp_path):
    """Check each account action against a browser and a live automation identity.

    :param tmp_path: Empty test-owned service root.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_actions))


async def exercise_actions(wire, engine, host):
    """Ignore unsaved grants while changing credentials and checking stale actions.

    :param wire: Local service transport.
    :param engine: Scheduler journal.
    :param host: Local Worker.
    :returns: None.
    """
    async with open_monitor(wire) as desk, open_browser(desk) as admin, open_browser(desk) as bob:
        sessions = desk.service.sessions
        sessions.set_password("admin", PASSWORD)
        await sign_in(admin, "admin")
        first = await read_account(admin, "bob")
        assert first["has_token"] and not first["has_password"]
        assert set(first) == {
            "principal",
            "enabled",
            "rights",
            "folders",
            "has_token",
            "has_password",
            "revision",
        }
        sessions.set_password("bob", PASSWORD, reset=False)
        await sign_in(bob, "bob")
        draft = dict(principal="bob", rights=["audit"], folders={})
        reset = dict(action="password", user=draft, password=PASSWORD + "2")
        obsolete = await admin.post("accounts", json=dict(reset, revision=first["revision"]))
        assert obsolete.status_code == 409 and obsolete.json()["code"] == "account_changed"
        assert (await bob.get("session")).is_success
        previous = await read_account(admin, "bob")
        await send_action(admin, "accounts", dict(reset, revision=previous["revision"]))
        assert (await bob.get("session")).status_code == 401
        assert (await desk.get("workers", headers=desk.other)).is_success
        record = await read_account(admin, "bob")
        assert record["has_password"] and record["has_token"]
        assert record["rights"] == ["task_execute"] and record["revision"] != previous["revision"]
        assert (await sign_in(bob, "bob", PASSWORD + "2"))["must_change"]
        change = dict(current_password=PASSWORD + "2", new_password=PASSWORD + "3")
        await send_action(bob, "account/password", change)
        await sign_in(bob, "bob", PASSWORD + "3")

        await save_grants(admin, dict(draft, rights=["task_view"]))
        assert (await bob.get("session")).json()["rights"] == ["task_view"]
        assert (await desk.get("workers", headers=desk.other)).is_success
        await send_action(admin, "accounts", dict(action="revoke", user=draft))
        assert (await desk.get("workers", headers=desk.other)).status_code == 401
        assert (await bob.get("session")).json()["rights"] == ["task_view"]
        record = await read_account(admin, "bob")
        assert record["has_password"] and not record["has_token"]

        token = issue_header(sessions.store, "bob", ["task_execute"])
        assert (await bob.get("session")).json()["rights"] == ["task_execute"]
        await send_action(admin, "accounts", dict(action="disable", user=draft))
        assert (await bob.get("session")).status_code == 401
        assert (await desk.get("workers", headers=token)).status_code == 401
        stored = await read_account(admin, "bob")
        assert not stored["enabled"] and not stored["has_token"] and stored["has_password"]
        assert stored["rights"] == ["task_execute"]
        reviewed, _ = await review_grants(admin, dict(draft, rights=stored["rights"]))
        assert not reviewed["enabled"] and reviewed["changes"] == []
        assert reviewed["before"]["read_formal"] == [dict(folder_id="", right="task_execute")]
        enable = dict(action="enable", user=draft, revision=stored["revision"])
        await send_action(admin, "accounts", enable)
        assert (await bob.get("session")).status_code == 401
        assert (await desk.get("workers", headers=token)).status_code == 401
        assert (await sign_in(bob, "bob", PASSWORD + "3"))["rights"] == ["task_execute"]
        public = (await admin.get("accounts")).text + str(reviewed)
        audit = str(list(map(tuple, sessions.db.execute("SELECT * FROM audit_events"))))
        for secret in (PASSWORD, token["Authorization"].split()[1], "$argon2"):
            assert secret not in public and secret not in audit
