"""Exercise folder edits without changing the identity of any trading template."""

import asyncio
import hashlib
import json

from config_examples import make_change, open_market, send_action
from scenarios.template_scenario import PRICING
from seedrail_management.identity.access_store import AccessStore


async def reject_change(desk, action, fields, code, headers=None):
    """Verify a refused edit leaves the entire catalog intact.

    :param desk: Authorized editor with alternate account headers.
    :param action: Mutation under test.
    :param fields: Untrusted request.
    :param code: Expected public failure reason.
    :param headers: Optional alternate principal.
    :returns: None.
    """
    before = await send_action(desk, "status")
    response = await desk.post(action, json=fields, headers=headers)
    assert response.status_code in (403, 404, 409, 422) and response.json()["code"] == code
    assert await send_action(desk, "status") == before


def test_reorganize_markets(tmp_path):
    """Keep independent trading desks in a shared tree and reject stale edits.

    :param tmp_path: Test-owned Management journal.
    :returns: None.
    """

    async def organize_folders():
        """Rename, nest and remove empty directories with durable receipts.

        :returns: Surviving folder and its creation request for the restart check.
        """
        async with open_market(tmp_path) as desk:
            europe = make_change("", name="Europe", parent_id="")
            await reject_change(desk, "create_folder", europe, "permission_denied", desk.read)
            region = await send_action(desk, "create_folder", europe)
            assert await send_action(desk, "create_folder", europe) == region
            await reject_change(desk, "create_folder", europe | dict(name="EU"), "request_changed")
            create = make_change("", name="EUROPE", parent_id="")
            await reject_change(desk, "create_folder", create, "folder_exists", desk.bob)
            await reject_change(
                desk, "create_folder", create | dict(name="../Rates"), "invalid_config_name"
            )
            await reject_change(
                desk, "create_folder", create | dict(parent_id="gone"), "unknown_folder"
            )
            london = make_change("", name="伦敦", parent_id=region["folder_id"])
            child = await send_action(desk, "create_folder", london, desk.bob)
            await reject_change(
                desk, "delete_folder", make_change("", **region), "folder_not_empty"
            )
            for parent in (child, region):
                move = make_change("", **region, parent_id=parent["folder_id"], name="Europe")
                await reject_change(desk, "update_folder", move, "folder_cycle")
            move = make_change("", **child, name="Europe", parent_id="")
            await reject_change(desk, "update_folder", move, "folder_exists")
            await reject_change(desk, "update_folder", move | dict(folder_id=""), "unknown_folder")
            await reject_change(
                desk, "update_folder", make_change("", **child, name="UK"), "unknown_folder"
            )
            uk = await send_action(
                desk, "update_folder", make_change("", **child, name="UK", parent_id="")
            )
            assert uk["folder_id"] == child["folder_id"] and uk["stamp"] != child["stamp"]
            await reject_change(desk, "delete_folder", make_change("", **child), "folder_changed")
            await reject_change(desk, "update_folder", move, "folder_changed")
            archived = await send_action(desk, "delete_folder", make_change("", **uk))
            assert archived == {"deleted": child["folder_id"]}
            await reject_change(desk, "delete_folder", make_change("", **uk), "unknown_folder")
            events = desk.store.db.execute(
                "SELECT principal, context FROM audit_events WHERE request_id=?",
                (europe["request_id"],),
            ).fetchall()
            assert len(events) == 1 and events[0]["principal"] == "alice"
            assert json.loads(events[0]["context"]) == dict(**region, name="Europe", parent_id="")
            return europe, region

    europe, region = asyncio.run(organize_folders())

    async def restore_tree():
        """Recover the exact folder and its original acknowledgment.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            assert await send_action(desk, "create_folder", europe) == region
            catalog = await send_action(desk, "status", headers=desk.read)
            assert catalog["folders"] == [dict(**region, parent_id="", name="Europe")]
            assert catalog["templates"] == catalog["files"] == catalog["versions"] == []

    asyncio.run(restore_tree())


def test_move_pricing(tmp_path):
    """Move a template during editing without taking ownership or losing drafts.

    :param tmp_path: Empty library.
    :returns: None.
    """

    async def move_file():
        """Check that version and folder stamps have different scopes.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            target = await send_action(
                desk, "create_folder", make_change("", name="股价", parent_id="")
            )
            folder_id = target["folder_id"]
            create = make_change(folder_id=folder_id, branch="东京", source=PRICING)
            await reject_change(desk, "save_as", create | dict(folder_id="lost"), "unknown_folder")
            tokyo = await send_action(desk, "save_as", create)
            await reject_change(
                desk, "delete_folder", make_change("", **target), "folder_not_empty"
            )
            duplicate = make_change(folder_id="", branch="巴黎", source="Other template")
            await reject_change(desk, "save_as", duplicate, "template_exists")
            catalog = await send_action(desk, "status")
            file = catalog["files"][0]
            assert file["folder_id"] == folder_id and file["template"] == "pricing"
            assert file["head"] == catalog["versions"][0]["version"] and not file["active"]
            move = make_change(folder_id="", stamp=file["stamp"])
            await reject_change(desk, "move_file", move, "permission_denied", desk.read)
            await reject_change(desk, "move_file", move | dict(template="nav"), "unknown_template")
            await reject_change(desk, "move_file", move | dict(folder_id="lost"), "unknown_folder")
            await reject_change(desk, "move_file", move | dict(folder_id=None), "unknown_folder")
            moved = await send_action(desk, "move_file", move, desk.bob)
            assert moved["stamp"] != file["stamp"] and moved["folder_id"] == ""
            assert await send_action(desk, "move_file", move, desk.bob) == moved
            stale = make_change(folder_id=folder_id, stamp=file["stamp"])
            await reject_change(desk, "move_file", stale, "file_changed")
            await send_action(desk, "delete_folder", make_change("", **target))
            current = await send_action(desk, "status")
            assert current["versions"] == catalog["versions"]
            assert current["files"] == [file | moved]
            update = make_change(**tokyo, source=PRICING.replace("exchange", "backup"))
            await reject_change(desk, "save", update, "branch_owner_required", desk.bob)
            await send_action(desk, "save", update)
            assert (await send_action(desk, "status"))["files"] == current["files"]

    asyncio.run(move_file())


def test_upgrade_library(tmp_path):
    """Open a trial database whose template table predates the directory tree.

    :param tmp_path: Temporary application directory.
    :returns: None.
    """
    old_request = (
        '{"template":"pricing","branch":"London","version":"","stamp":"","source":"draft",'
        '"official":null,"note":"","day":null,"parameters":{},"request_id":"march-quote"}'
    )
    receipt = dict(version="march-prices", stamp="initial")
    with AccessStore(tmp_path / "desk.db") as store, store.db:
        store.db.execute("CREATE TABLE template_groups(template TEXT PRIMARY KEY)")
        store.db.executemany("INSERT INTO template_groups VALUES(?)", [("pricing",), ("nav",)])
        store.db.execute("""CREATE TABLE template_versions(
            version TEXT PRIMARY KEY, template TEXT, branch TEXT, name_key TEXT, official INTEGER,
            owner TEXT, source TEXT, stamp TEXT, note TEXT, updated TEXT)""")
        store.db.execute("""INSERT INTO template_versions VALUES(
            'march-prices','pricing','London','london',NULL,'alice','revised','newer','','2026-03-02')""")
        store.db.execute("""INSERT INTO template_versions VALUES(
            'reference','pricing',NULL,NULL,1,'admin','old feed','archived','','2026-03-01')""")
        store.db.execute("""CREATE TABLE template_receipts(
            owner TEXT, request TEXT, fingerprint TEXT, result TEXT, PRIMARY KEY(owner,request))""")
        store.db.execute(
            "INSERT INTO template_receipts VALUES('alice','march-quote',?,?)",
            (hashlib.sha256(("save_as" + old_request).encode()).hexdigest(), json.dumps(receipt)),
        )

    async def open_library():
        """Verify existing IDs appear once in the root with independent move stamps.

        :returns: Folder metadata for comparison after restart.
        """
        async with open_market(tmp_path) as desk:
            assert await send_action(desk, "save_as", json.loads(old_request)) == receipt
            assert await send_action(desk, "receipt", dict(request_id="march-quote")) == receipt
            saved = await send_action(
                desk, "read", dict(template="pricing", version="march-prices")
            )
            assert saved["source"] == "revised" and saved["stamp"] == "newer"
            catalog = await send_action(desk, "status")
            assert len(catalog["versions"]) == 3
            assert all(f["head"] and not f["active"] for f in catalog["files"])
            archived = desk.store.db.execute(
                "SELECT source FROM legacy_template_references"
            ).fetchall()
            assert [r["source"] for r in archived] == ["old feed"]
            assert not any(r["version"] == "reference" for r in catalog["versions"])
            files = catalog["files"]
            assert [f["template"] for f in files] == ["nav", "pricing"]
            assert len({f["stamp"] for f in files}) == 2 and all(
                f["folder_id"] == "" for f in files
            )
            return files

    assert asyncio.run(open_library()) == asyncio.run(open_library())
