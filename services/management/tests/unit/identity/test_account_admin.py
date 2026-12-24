"""Check the built-in account boundary."""

import asyncio

from management_examples import open_monitor
from rpc_scenarios import run_scenario
from session_examples import PASSWORD, open_browser, sign_in


def test_administer_desk(tmp_path):
    """Prevent the reserved administrator from granting itself trading authority.

    :param tmp_path: Disposable services.
    :returns: None.
    """

    async def manage_users(wire, engine, host):
        """Provision a trader while retaining a separate audit role.

        :param wire: Isolated network.
        :param engine: Scheduler.
        :param host: Worker.
        :returns: None.
        """
        async with open_monitor(wire) as desk, open_browser(desk) as browser:
            desk.service.sessions.set_password("admin", PASSWORD)
            assert not (await sign_in(browser, "admin"))["must_change"]
            assert (await browser.get("workers")).status_code == 403
            assert (
                await browser.post(
                    "account/password",
                    json=dict(current_password=PASSWORD, new_password=PASSWORD + "1"),
                )
            ).status_code == 403
            user = dict(principal="admin", rights=[])
            body = dict(action="grant", user=user)
            assert (await browser.post("accounts", json=body)).status_code == 403
            user.update(principal="trader")
            assert (await browser.post("accounts", json=body)).status_code == 404
            assert (
                await browser.post(
                    "accounts", json=dict(body, action="password", password=PASSWORD)
                )
            ).is_success
            user.update(folders={"deleted": ["task_execute"]})
            assert (await browser.post("accounts", json=body)).status_code == 404
            user.update(rights=["task_execute"], folders={})
            for action in ["grant", "revoke", "disable", "enable"]:
                assert (await browser.post("accounts", json=dict(body, action=action))).is_success
            assert (await desk.post("accounts", json=body)).status_code == 403
            assert (await desk.get("one-off-folders")).json() == {"": "Task Group Root"}
            roster = (await browser.get("accounts")).json()["accounts"]
            assert [r["rights"] for r in roster if r["principal"] == "trader"] == [["task_execute"]]
            assert "admin" not in [r["principal"] for r in roster]
            assert (await desk.get("accounts")).is_success

    asyncio.run(run_scenario(tmp_path, manage_users))
