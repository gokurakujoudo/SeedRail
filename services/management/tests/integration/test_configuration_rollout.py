"""Verify two research groups, independent simulated coverage and a disabled handoff."""

import asyncio

from config_examples import PRICES, create_market, open_market, run_local
from scenarios.template_scenario import PRICING


def test_review_shared_feed(tmp_path):
    """Revalidate both research groups after changing one shared market source.

    :param tmp_path: Temporary application and Git storage.
    :returns: None.
    """
    config = create_market(tmp_path)
    root = config.config_repo
    nav = "groups/nav.lclcfg"
    feed = "common/source.lclcfg"
    (root / "common").mkdir()
    template = PRICING.replace(
        'parameters.source.default: "exchange"', 'using "../common/source.lclcfg"'
    )
    (root / PRICES).write_bytes(template.encode())
    (root / nav).write_bytes(template.replace("pricing", "nav").encode())
    (root / feed).write_bytes(b'__LCL_VERSION__: 1\nparameters.source.default: "primary"\n')
    run_local(root, "add", ".")
    run_local(root, "commit", "-m", "Share London feed")

    async def simulate_day():
        """Ensure a second tab cannot reuse a preview made before the last save.

        :returns: None.
        """
        async with open_market(tmp_path, config) as desk:

            async def send_action(action, **kwargs):
                """Require an accepted desk request.

                :param action: Configuration route.
                :param kwargs: Explicit payload.
                :returns: Authorized response.
                """
                return (await desk.post(action, json=kwargs)).raise_for_status().json()

            state = await send_action("status")
            origin = dict(repo=state["repo"], base=state["base"], commit=state["base"])
            files = (await send_action("browse", **origin))["files"]
            key = (await send_action("create", **origin))["draft"]
            files[feed] = files[feed].replace("primary", "secondary")
            working = dict(**origin, draft=key, revision=0)
            await send_action("save", **working, files=files)
            working["revision"] = 1
            sample = dict(day="2026-02-09", parameters={"portfolio": "London"})
            first = await send_action("preview", **working, path=PRICES, **sample)
            assert first["missing"] == ["nav"]
            assert "secondary" in str(first["preview"]["tasks"])
            both = await send_action("preview", **working, path=nav, **sample)
            assert not both["missing"]
            files[nav] = files[nav] + "\nenabled: False\n"
            await send_action("save", **working, files=files)
            working["revision"] = 2
            stale = dict(
                **working, message="Move to secondary", request_id="london", proof=both["proof"]
            )
            assert (await desk.post("commit", json=stale)).json()["code"] == "preview_required"
            verified = await send_action("preview", **working, path=PRICES, **sample)
            assert verified["groups"]["nav"]["enabled"] is False and not verified["missing"]
            result = await send_action("commit", **(stale | {"proof": verified["proof"]}))
            assert result["status"] == "committed"
            return result["target"], state["base"], stale | {"proof": verified["proof"]}

    target, base, original = asyncio.run(simulate_day())
    assert run_local(root, "rev-parse", "main").decode().strip() == base
    assert b"enabled: False" in run_local(root, "show", target + ":" + nav)
    assert b"primary" in (root / feed).read_bytes()

    async def reopen_desk():
        """Read a historical receipt through a new service instance.

        :returns: None.
        """
        async with open_market(tmp_path, config) as desk:
            resumed = (await desk.post("commit", json=original)).raise_for_status().json()
            assert resumed["target"] == target
            assert desk.store.db.execute("SELECT count(*) FROM config_commits").fetchone()[0] == 1
            assert desk.store.db.execute("SELECT count(*) FROM requests").fetchone()[0] == 0

    asyncio.run(reopen_desk())
