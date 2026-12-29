"""Check the full effect of removing inherited desk permissions before saving."""

import asyncio

from config_examples import make_change, send_action
from grant_examples import read_account, review_grants, save_grants
from management_examples import open_monitor
from rpc_scenarios import run_scenario
from seedrail_management.identity.folder_access import DeskIdentity
from session_examples import PASSWORD, open_browser, sign_in


async def add_folder(desk, name, parent=""):
    """Create a desk in the same library the account route reads.

    :param desk: Management client.
    :param name: User-visible directory name.
    :param parent: Optional parent ID.
    :returns: New folder ID.
    """
    result = await send_action(
        desk, "config/create_folder", make_change("", name=name, parent_id=parent), desk.admin
    )
    return result["folder_id"]


async def expect_rejection(browser, route, body, code, status=409):
    """Check a business refusal without accepting a transport failure.

    :param browser: Caller.
    :param route: Preview or save route.
    :param body: Public input.
    :param code: Expected business reason.
    :param status: HTTP status.
    :returns: None after verifying the refusal.
    """
    reply = await browser.post(route, json=body)
    assert reply.status_code == status and reply.json()["code"] == code, reply.text


def test_review_inheritance(tmp_path):
    """Distinguish a removed source from loss of access on UK and US desks.

    :param tmp_path: Isolated management and runtime files.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, inspect_inheritance))


async def inspect_inheritance(wire, engine, host):
    """Compare direct, inherited and implicit grants without reading business records.

    :param wire: Local service network.
    :param engine: Scheduler journal.
    :param host: Local Worker.
    :returns: None.
    """
    async with open_monitor(wire) as desk, open_browser(desk) as browser:
        sessions = desk.service.sessions
        sessions.set_password("admin", PASSWORD)
        await sign_in(browser, "admin")
        fund = await add_folder(desk, "基金")
        uk = await add_folder(desk, "UK", fund)
        us = await add_folder(desk, "US", fund)
        await add_folder(desk, "Other")
        inherited = {fund: ["task_execute"]}
        original = dict(principal="bob", rights=[], folders={**inherited, uk: ["task_view"]})
        sessions.replace_grants(DeskIdentity(**original))
        before = list(sessions.db.iterdump())
        wire.after = lambda: None

        first, _ = await review_grants(browser, dict(original, folders=inherited), uk)
        assert first["principal"] == "bob" and first["enabled"] and first["folder_id"] == uk
        assert first["total"] == 5 and first["changes"] == []
        source = dict(folder_id=fund, right="task_execute")
        assert first["before"]["task_view"] == [source, dict(folder_id=uk, right="task_view")]
        assert first["after"]["task_view"] == first["after"]["read_formal"] == [source]
        assert not first["after"]["read_temporary"]

        summary = dict(original, folders={uk: ["task_view"]})
        second, _ = await review_grants(browser, summary, uk)
        assert not second["after"]["read_formal"]
        assert second["after"]["task_view"] == [dict(folder_id=uk, right="task_view")]
        lost = {item["folder_id"]: sorted(item["lost"]) for item in second["changes"]}
        assert len(second["changes"]) == 3 and not any(r["gained"] for r in second["changes"])
        all_formal = ["read_formal", "task_execute", "task_view"]
        assert lost == {fund: all_formal, uk: all_formal[:2], us: all_formal}

        approval = "task_group_config_approval"
        last, save = await review_grants(browser, dict(original, folders={uk: [approval]}), uk)
        assert not last["after"]["task_view"] and not last["after"]["read_formal"]
        assert last["after"]["task_group_config_view"] == [dict(folder_id=uk, right=approval)]
        changed = next(item for item in last["changes"] if item["folder_id"] == uk)
        assert sorted(changed["gained"]) == [approval, "task_group_config_view"]
        assert sorted(changed["lost"]) == all_formal
        assert before == list(sessions.db.iterdump()) and wire.after is not None

        assert await send_action(browser, "accounts", save) == {"applied": True}
        assert (await read_account(browser, "bob"))["folders"] == {uk: [approval]}
        assert (await desk.get("workers", headers=desk.other)).status_code == 403


def test_review_audit_scope(tmp_path):
    """Keep audit reads global and any additional execution authority local.

    :param tmp_path: Private journal directory.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, inspect_audit))


async def inspect_audit(wire, engine, host):
    """Check that audit conveys read access but no impersonation privileges.

    :param wire: Local HTTP transport.
    :param engine: Scheduler journal.
    :param host: Local Worker.
    :returns: None.
    """
    async with open_monitor(wire) as desk, open_browser(desk) as browser:
        sessions = desk.service.sessions
        sessions.set_password("admin", PASSWORD)
        await sign_in(browser, "admin")
        uk = await add_folder(desk, "UK")
        us = await add_folder(desk, "US")
        auditor = dict(principal="bob", rights=["audit"], folders={})
        sessions.replace_grants(DeskIdentity(**auditor))
        assert (await desk.get("accounts", headers=desk.other)).is_success
        candidate = dict(auditor, folders={uk: ["task_execute"]})
        preview, commit = await review_grants(browser, candidate, uk)
        audit = dict(folder_id="", right="audit")
        for right in ("task_view", "read_formal", "read_temporary", "task_group_config_view"):
            assert preview["before"][right] == [audit]
        assert not preview["before"]["task_execute"]
        assert preview["after"]["read_formal"] == [audit, dict(folder_id=uk, right="task_execute")]
        assert preview["changes"] == [dict(folder_id=uk, gained=["task_execute"], lost=[])]
        sibling, _ = await review_grants(browser, candidate, us)
        assert sibling["after"]["read_formal"] == [audit] and not sibling["after"]["task_execute"]
        blocked = dict(user=candidate, revision=commit["revision"])
        reply = await desk.post("accounts/preview", json=blocked, headers=desk.other)
        assert reply.status_code == 403 and reply.json()["code"] == "permission_denied"
        protected = dict(user=dict(principal="admin", rights=[], folders={}))
        await expect_rejection(browser, "accounts/preview", protected, "protected_account", 403)
        assert (await browser.get("workers")).status_code == 403
        assert (await read_account(browser, "bob"))["folders"] == {}


def test_reject_stale_changes(tmp_path):
    """Refuse a lost update, including changes made by an external credential issuer.

    :param tmp_path: Temporary isolated service root.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, check_concurrent_edits))


async def check_concurrent_edits(wire, engine, host):
    """Invalidate confirmations on a replaced draft, account, session or directory tree.

    :param wire: Service transport.
    :param engine: Scheduler journal.
    :param host: Local Worker.
    :returns: None.
    """
    async with open_monitor(wire) as desk, open_browser(desk) as a, open_browser(desk) as b:
        sessions = desk.service.sessions
        sessions.set_password("admin", PASSWORD)
        for browser in (a, b):
            await sign_in(browser, "admin")
        target = dict(principal="bob", rights=["task_view"], folders={})
        _, request = await review_grants(a, target)
        current = dict(revision=request["revision"], user=target)
        route = "accounts/preview"
        await expect_rejection(a, route, dict(current, folder_id="gone"), "unknown_folder", 404)
        await expect_rejection(
            a, route, dict(user=dict(principal="gone", rights=[])), "unknown_account", 404
        )
        incomplete = dict(current, user=dict(principal="bob", rights=[]))
        await expect_rejection(a, route, incomplete, "incomplete_scope")
        legacy = dict(action="grant", user=target)
        await expect_rejection(a, "accounts", legacy, "preview_required")
        await expect_rejection(a, "accounts", dict(current, action="grant"), "preview_required")
        await expect_rejection(b, "accounts", request, "preview_required")
        altered = dict(request, user=dict(target, rights=["audit"]))
        await expect_rejection(a, "accounts", altered, "preview_required")
        assert (await read_account(a, "bob"))["rights"] == ["task_execute"]
        await save_grants(b, dict(target, rights=["one_off_task_execute"]))
        await expect_rejection(a, "accounts", request, "account_changed")
        await expect_rejection(a, route, current, "account_changed")
        assert (await read_account(a, "bob"))["rights"] == ["one_off_task_execute"]

        _, request = await review_grants(a, target)
        key = await add_folder(desk, "UK")
        await expect_rejection(a, "accounts", request, "account_changed")
        _, request = await review_grants(a, target)
        await expect_rejection(a, "accounts", dict(request, folder_id=key), "preview_required")
        # The issuer can rotate a token while leaving every public flag unchanged.
        sessions.store.set_access(DeskIdentity(principal="bob", rights=["one_off_task_execute"]))
        await expect_rejection(a, "accounts", request, "account_changed")
        with sessions.db:
            sessions.db.execute(
                "UPDATE template_folders SET parent_id=? WHERE folder_id=?", (key, key)
            )
        unreachable = dict(user=target, revision=(await read_account(a, "bob"))["revision"])
        await expect_rejection(a, route, unreachable, "incomplete_scope")
        with sessions.db:
            sessions.db.execute("UPDATE template_folders SET folder_id='',parent_id=''")
        unreachable.update(revision=(await read_account(a, "bob"))["revision"])
        await expect_rejection(a, route, unreachable, "incomplete_scope")
        assert (await read_account(a, "bob"))["rights"] == ["one_off_task_execute"]
