"""Protect one named draft per author and keep version history template-local."""

import asyncio

from config_examples import make_change, open_market, send_action
from scenarios.template_scenario import PRICING


def test_edit_parallel_groups(tmp_path):
    """Let separate markets reuse a branch name and reject a delayed overwrite.

    :param tmp_path: Empty Management home.
    :returns: None.
    """

    async def edit_groups():
        """Exercise optimistic writes and replay after a lost response.

        :returns: The committed request and receipt.
        """
        async with open_market(tmp_path) as desk:
            assert await send_action(desk, "status") == {
                "templates": [],
                "versions": [],
                "files": [],
                "folders": [],
            }
            first = make_change(branch="归档 A", source=PRICING)
            current = await send_action(desk, "save_as", first)
            assert await send_action(desk, "save_as", first) == current
            assert (await desk.post("save_as", json=first | dict(source="x"))).json()[
                "code"
            ] == "request_changed"
            second = make_change("nav", branch="归档 A", source=PRICING.replace("pricing", "nav"))
            other = await send_action(desk, "save_as", second, desk.bob)
            assert other["version"] != current["version"]
            collision = make_change(branch="归档 a", source="in progress")
            assert (await desk.post("save_as", json=collision, headers=desk.bob)).json()[
                "code"
            ] == "branch_exists"
            text = PRICING.replace("exchange", "backup")
            edit = make_change(**current, source=text)
            updated = await send_action(desk, "save", edit)
            assert updated["version"] == current["version"] and updated["stamp"] != current["stamp"]
            assert (await desk.post("save", json=make_change(**current, source="old"))).json()[
                "code"
            ] == "version_changed"
            assert (await desk.post("delete", json=make_change(**current))).status_code == 409
            assert (
                await desk.post("read", json=dict(template="nav", version=updated["version"]))
            ).status_code == 404
            assert (
                await send_action(desk, "read", dict(template="pricing", **updated), desk.read)
            )["source"] == text
            catalog = await send_action(desk, "status")
            assert len(catalog["versions"]) == 2
            assert all(v["official"] is None for v in catalog["versions"])
            return edit, updated

    edit, updated = asyncio.run(edit_groups())

    async def recover_edit():
        """Confirm an overwrite survived a restart without creating history.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            assert await send_action(desk, "save", edit) == updated
            assert (
                await send_action(desk, "receipt", dict(request_id=edit["request_id"])) == updated
            )
            assert (await desk.post("receipt", json=edit, headers=desk.bob)).status_code == 404
            assert (await desk.post("save", json={"template": "pricing"})).status_code == 422

    asyncio.run(recover_edit())


def test_copy_and_remove(tmp_path):
    """A copy survives deletion and a stale tab cannot target a reused name.

    :param tmp_path: Temporary library.
    :returns: None.
    """

    async def copy_prices():
        """Test ownership separately from the right to read a colleague's work.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            create = make_change(branch="亚洲", source=PRICING)
            assert (await desk.post("status", json={}, headers=desk.ops)).status_code == 403
            assert (await desk.post("save_as", json=create, headers=desk.read)).status_code == 403
            first = await send_action(desk, "save_as", create)
            for action in ["save", "delete"]:
                rejected = await desk.post(
                    action, json=make_change(**first, source="error"), headers=desk.bob
                )
                assert rejected.status_code == 403
            copy = await send_action(desk, "save_as", make_change(**first, branch="欧洲"), desk.bob)
            assert (await send_action(desk, "read", dict(template="pricing", **copy)))[
                "source"
            ] == PRICING
            remove = make_change(**first)
            assert await send_action(desk, "delete", remove) == {"deleted": first["version"]}
            assert await send_action(desk, "delete", remove) == {"deleted": first["version"]}
            new = await send_action(
                desk, "save_as", make_change(branch="亚洲", source="unfinished")
            )
            assert new["version"] != first["version"]
            assert (await desk.post("delete", json=make_change(**first))).status_code == 404
            await send_action(desk, "delete", make_change(**new))
            await send_action(desk, "delete", make_change(**copy), desk.bob)
            catalog = await send_action(desk, "status")
            assert catalog["templates"] == ["pricing"] and catalog["versions"] == []
            assert [f["template"] for f in catalog["files"]] == ["pricing"]

    asyncio.run(copy_prices())
