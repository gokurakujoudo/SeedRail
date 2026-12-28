"""Check immutable price-review evidence, including successful but incorrect cases."""

import asyncio

from config_examples import make_change, open_market, send_action
from review_examples import FRIDAY_CLOSE, grant_reviewer, propose_prices, reject_action
from scenarios.template_scenario import PRICING


def test_select_price_lines(tmp_path):
    """Keep both sides and the original words when correcting a review note.

    :param tmp_path: Private library.
    :returns: None.
    """

    async def annotate_feed():
        """Select two lines describing the default feed.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            _, ref = await propose_prices(desk, source=PRICING, samples=[FRIDAY_CLOSE])
            note = dict(**ref, side="after", line=6, end_line=8, message="Feed?")
            for end in (4, 90):
                await reject_action(
                    desk, "comment", make_change(**(note | dict(end_line=end))), "invalid_position"
                )
            await send_action(desk, "comment", make_change(**note))
            event = (await send_action(desk, "review", ref))["rounds"][0]["events"][0]
            assert event["data"]["context"] == "\n".join(PRICING.splitlines()[5:8])
            edit = dict(**ref, comment_id=event["id"], message="Confirm the venue.")
            await reject_action(
                desk, "edit_comment", make_change(**edit), "comment_owner_required", desk.bob
            )
            await reject_action(
                desk,
                "edit_comment",
                make_change(**ref, comment_id=100, message="Missing"),
                "unknown_comment",
            )
            await send_action(desk, "edit_comment", make_change(**edit))
            await reject_action(desk, "edit_comment", make_change(**edit), "comment_changed")
            events = (await send_action(desk, "review", ref))["rounds"][0]["events"]
            assert [e["data"]["message"] for e in events] == ["Feed?", "Confirm the venue."]
            assert events[-1]["data"]["comment_id"] == event["id"]
            assert events[-1]["data"]["end_line"] == 8

    asyncio.run(annotate_feed())


def test_associate_successful_prices(tmp_path):
    """Keep scratch inputs out of the durable database until explicitly saved.

    :param tmp_path: Private fund environment.
    :returns: None.
    """

    async def review_prices():
        """Reject a technically valid but unsuitable market venue.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            voter = grant_reviewer(desk)
            _, ref = await propose_prices(desk, source=PRICING, samples=[FRIDAY_CLOSE])
            private = await send_action(
                desk, "simulate_review", make_change(**ref, samples=[FRIDAY_CLOSE]), voter
            )
            assert not desk.store.db.execute("SELECT * FROM main.review_trials").fetchall()
            sample = dict(
                title="Monday feed",
                day="2026-02-09",
                expressions={"portfolio": 'f"UK-{as_of_date}"'},
            )
            wrong = await send_action(
                desk,
                "simulate_review",
                make_change(**ref, samples=[sample | dict(expressions={"portfolio": "3"})]),
                voter,
            )
            assert wrong["results"][0]["after"] == dict(
                error="invalid_expression", parameter="portfolio"
            )
            outcome = await send_action(
                desk, "simulate_review", make_change(**ref, samples=[sample]), voter
            )
            row = outcome["results"][0]
            assert row["after"]["preview"]["group"] == 'pricing("UK-2026-02-09")'
            assert row["sample"]["title"] == "Monday feed"
            await send_action(desk, "share_trial", make_change(**ref, trial=row["trial"]), voter)
            assert [
                r["trial"] for r in desk.store.db.execute("SELECT * FROM main.review_trials")
            ] == [row["trial"]]
            await send_action(
                desk,
                "request_changes",
                make_change(**ref, trial=row["trial"], message="Wrong market"),
                voter,
            )
            review = await send_action(desk, "review", ref)
            assert review["requests"] == ["rates"] and review["checks"] == "passed"
            attempt = review["rounds"][0]["checks"][0]["attempt"]
            await send_action(
                desk, "approve", make_change(**ref, trial=f"formal:{attempt}:0"), voter
            )
            assert (await send_action(desk, "review", ref))["approvals"] == ["rates"]
            assert private["results"][0]["trial"] != row["trial"]

    asyncio.run(review_prices())
