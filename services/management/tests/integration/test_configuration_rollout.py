"""Exercise independent, single-file versions without registering production work."""

import asyncio

from config_examples import make_change, open_market, send_action
from scenarios.template_scenario import ROLLOVER


def test_review_independent_feeds(tmp_path):
    """Simulate the London close while a separate unfinished valuation draft exists.

    :param tmp_path: Empty durable version database.
    :returns: None.
    """

    async def simulate_prices():
        """A failed draft in one template must never block another.

        :returns: The final disabled branch identity.
        """
        async with open_market(tmp_path) as desk:
            nav = await send_action(
                desk, "save_as", make_change("nav", branch="伦敦", source="unfinished"), desk.bob
            )
            assert (await desk.post("check", json=dict(template="nav", **nav))).status_code == 422
            first = await send_action(desk, "save_as", make_change(branch="伦敦", source=ROLLOVER))
            price = dict(template="pricing", **first)
            form = await send_action(desk, "check", price)
            assert form["parameters"]["portfolio"]["type"] == "str"
            sample = dict(day="2026-02-06", parameters=dict(portfolio="A"))
            assert (
                await desk.post(
                    "preview",
                    json=price | sample | dict(parameters=dict(portfolio="password:blocked")),
                )
            ).status_code == 422
            result = await send_action(desk, "preview", price | sample, desk.read)
            assert "20260209" in result["preview"]["tasks"][0]["argv"]
            other = await send_action(
                desk,
                "save_as",
                make_change(**first, branch="备用", source=ROLLOVER.replace("exchange", "backup")),
                desk.bob,
            )
            updated = await send_action(
                desk, "save", make_change(**first, source=ROLLOVER + "\nenabled: False\n")
            )
            assert (
                await send_action(desk, "preview", dict(template="pricing", **updated, **sample))
            ) == {"enabled": False, "parameters": {}}
            assert (
                "backup"
                in (await send_action(desk, "read", dict(template="pricing", **other)))["source"]
            )
            assert desk.store.db.execute("SELECT COUNT(*) FROM requests").fetchone()[0] == 0
            assert (
                desk.store.db.execute(
                    "SELECT count(*) FROM template_versions WHERE official IS NOT NULL"
                ).fetchone()[0]
                == 0
            )
            return updated

    updated = asyncio.run(simulate_prices())

    async def inspect_restart():
        """Verify exactly one current draft survives each overwrite.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            state = await send_action(desk, "status")
            assert len(state["versions"]) == 3
            assert (
                "enabled: False"
                in (await send_action(desk, "read", dict(template="pricing", **updated)))["source"]
            )

    asyncio.run(inspect_restart())
