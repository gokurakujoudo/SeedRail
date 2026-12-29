"""Keep unavailable calendar exceptions separate from broken dependencies."""

import asyncio

from config_examples import make_change, open_market, send_action
from review_examples import FRIDAY_CLOSE, grant_reviewer, propose_prices, reject_action
from scenarios.template_scenario import PRICING

WAIT_FOR_NAV = (
    PRICING
    + """
upstream: groups.nav(portfolio)
tasks.prices.depends: upstream.publish(as_of_date=upstream.seeder.business_calendar.prev_bd(as_of_date))
"""
)


def test_review_inactive_calendar(tmp_path):
    """Require independent explanations when the first two markets bootstrap together.

    :param tmp_path: Test-owned Management database.
    :returns: None.
    :raises AssertionError: A skipped check passes silently or missing votes are accepted.
    """

    async def review_quotes():
        """Compare one revision blocked on NAV with the documented exception.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            voter = grant_reviewer(desk)
            original, ref = await propose_prices(desk, source=WAIT_FOR_NAV, samples=[FRIDAY_CLOSE])
            assert (await send_action(desk, "review", ref))["checks"] == "failed"
            justified = dict(
                FRIDAY_CLOSE, skip_reason="NAV activation follows the first FX release."
            )
            proposal = original | ref | {"samples": [justified]}
            proposal["request_id"] = "resubmit-with-note"
            updated = await send_action(desk, "submit_review", proposal)
            detail = await send_action(desk, "review", updated)
            assert detail["checks"] == "skipped"
            evidence = detail["rounds"][-1]["checks"][0]["results"][0]
            assert evidence["after"]["groups"] == ["nav"] and evidence["after"]["skipped"]
            assert evidence["sample"]["skip_reason"] == justified["skip_reason"]
            assert evidence["after"]["unavailable"][0]["reason"] == "missing"
            trial = await send_action(
                desk, "simulate_review", make_change(**updated, samples=[justified]), voter
            )
            assert "skipped" not in trial["results"][0]["after"]
            await reject_action(
                desk, "approve", make_change(**updated), "approval_note_required", voter
            )
            await send_action(
                desk,
                "approve",
                make_change(**updated, message="Activation will precede production."),
                voter,
            )
            _, peer = await propose_prices(desk, "Month end", WAIT_FOR_NAV, [justified])
            await send_action(
                desk, "approve", make_change(**peer, message="Release alongside NAV."), voter
            )
            await send_action(desk, "merge_review", make_change(**updated), desk.admin)
            refreshed = await send_action(desk, "review", peer)
            assert refreshed["revision"] == 2 and not refreshed["approvals"]
            assert refreshed["checks"] == "failed"
            assert not refreshed["rounds"][-1]["samples"][0].get("skip_reason")
            assert refreshed["rounds"][0]["samples"][0]["skip_reason"] == justified["skip_reason"]

    asyncio.run(review_quotes())


def test_default_import_name(tmp_path):
    """Acquire the stable group name from the upload before temporary staging.

    :param tmp_path: Empty library.
    :returns: None.
    :raises AssertionError: A temporary filename leaks into the group key.
    """

    async def import_funds():
        """Reopen the initial main version under its original identifier.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            source = PRICING.replace('task_group_template_id: "pricing"', "")
            main = await send_action(
                desk,
                "import",
                make_change(template="", source=source, filename="market_close.lclcfg"),
            )
            preview = await send_action(
                desk,
                "preview",
                dict(template="market_close", version=main["version"], **FRIDAY_CLOSE),
            )
            assert preview["preview"]["group"] == 'market_close("UK")'

    asyncio.run(import_funds())
