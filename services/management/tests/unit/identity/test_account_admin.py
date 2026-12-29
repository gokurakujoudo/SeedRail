"""Check the built-in account boundary."""

import asyncio

from config_examples import make_change, send_action
from grant_examples import read_account, review_grants, save_grants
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
                await browser.post("accounts", json=dict(body, action="create", password=PASSWORD))
            ).is_success
            user.update(folders={"deleted": ["task_execute"]})
            assert (await browser.post("accounts", json=body)).status_code == 404
            user.update(rights=["task_execute"], folders={})
            await save_grants(browser, user)
            for action in ["revoke", "disable", "enable"]:
                assert (await browser.post("accounts", json=dict(body, action=action))).is_success
            assert (await desk.post("accounts", json=body)).status_code == 403
            assert (await desk.get("one-off-folders")).json() == {"": "Task Group Root"}
            roster = (await browser.get("accounts")).json()["accounts"]
            assert [r["rights"] for r in roster if r["principal"] == "trader"] == [["task_execute"]]
            assert "admin" not in [r["principal"] for r in roster]
            assert (await desk.get("accounts")).is_success

    asyncio.run(run_scenario(tmp_path, manage_users))


def test_register_operators(tmp_path):
    """Distinguish account creation from password changes when two operators share a prefix.

    :param tmp_path: Isolated Management and Scheduler stores.
    :returns: None.
    """

    async def onboard_operators(wire, engine, host):
        """Keep Ann's credentials intact when a second administrator submits a stale form.

        :param wire: Test service network.
        :param engine: Isolated Scheduler.
        :param host: Simulated Worker.
        :returns: None.
        """
        async with open_monitor(wire) as desk, open_browser(desk) as browser:
            desk.service.sessions.set_password("admin", PASSWORD)
            await sign_in(browser, "admin")
            account = dict(principal="Ann", rights=[])
            opening = dict(action="create", user=account, password=PASSWORD)
            reset = dict(opening, action="password", password=PASSWORD + "2")
            assert (await browser.post("accounts", json=reset)).status_code == 404
            assert (await browser.post("accounts", json=opening)).is_success
            duplicate = await browser.post("accounts", json=dict(reset, action="create"))
            assert duplicate.status_code == 409 and duplicate.json()["code"] == "account_exists"
            async with open_browser(desk) as operator:
                assert (await sign_in(operator, "Ann"))["must_change"]
            assert (await browser.post("accounts", json=reset)).is_success
            account.update(principal="Anna")
            assert (await browser.post("accounts", json=opening)).is_success
            async with open_browser(desk) as operator:
                assert (await sign_in(operator, "Ann", PASSWORD + "2"))["must_change"]
                assert (await sign_in(operator, "Anna"))["must_change"]

    asyncio.run(run_scenario(tmp_path, onboard_operators))


def test_retain_history_grants(tmp_path):
    """Keep or remove existing grants on a retired trading desk without adding new ones.

    :param tmp_path: Disposable Management and Scheduler stores.
    :returns: None.
    """

    async def retire_desk(wire, engine, host):
        """Remove a seasonal desk before changing its operator's other duties.

        :param wire: Test service network.
        :param engine: Isolated Scheduler.
        :param host: Simulated Worker.
        :returns: None.
        """
        async with open_monitor(wire) as desk, open_browser(desk) as browser:
            desk.service.sessions.set_password("admin", PASSWORD)
            await sign_in(browser, "admin")
            folder = await send_action(
                desk,
                "config/create_folder",
                make_change("", name="Year end", parent_id=""),
                desk.admin,
            )
            key = folder["folder_id"]
            old = ["one_off_task_execute", "task_view"]
            user = dict(principal="bob", rights=[], folders={key: old})
            await save_grants(browser, user)
            await send_action(desk, "config/delete_folder", make_change("", **folder), desk.admin)
            replacement = await send_action(
                desk,
                "config/create_folder",
                make_change("", name="Year end", parent_id=""),
                desk.admin,
            )
            assert replacement["folder_id"] != key
            result, _ = await review_grants(browser, user, replacement["folder_id"])
            assert result["total"] == 2 and result["changes"] == []
            assert not result["before"]["read_temporary"] and not result["after"]["task_view"]
            user.update(rights=["task_group_config_view"])
            await save_grants(browser, user)
            user.update(folders={key: ["one_off_task_execute"]})
            await save_grants(browser, user)
            user.update(folders={key: old})
            revision = (await read_account(browser, "bob"))["revision"]
            denied = await browser.post("accounts/preview", json=dict(user=user, revision=revision))
            assert denied.status_code == 404 and denied.json()["code"] == "unknown_folder"
            roster = (await browser.get("accounts")).json()["accounts"]
            bob = next(r for r in roster if r["principal"] == "bob")
            assert bob["folders"] == {key: ["one_off_task_execute"]}
            assert bob["rights"] == ["task_group_config_view"]
            user.update(folders={})
            await save_grants(browser, user)

    asyncio.run(run_scenario(tmp_path, retire_desk))
