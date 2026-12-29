"""Exercise concurrent market changes and delayed simulation evidence."""

import asyncio
from threading import Event

from config_examples import make_change, open_market, send_action
from review_examples import DISABLED_GROUP, FRIDAY_CLOSE, grant_reviewer, propose_prices
from scenarios.template_scenario import PRICING
from seedrail_management.reviews import review_checks


def test_race_pricing_merges(tmp_path):
    """Advance pricing twice while valuation has an unrelated approved branch of the same name.

    :param tmp_path: Temporary Management journal.
    :returns: None.
    """

    async def merge_prices():
        """Only one writer may consume the two competing approvals against main v1.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            voter = grant_reviewer(desk)
            refs = []
            for name in ("London", "Tokyo"):
                _, ref = await propose_prices(desk, name)
                refs.append(ref)
                await send_action(desk, "approve", make_change(**ref), voter)
            nav = await send_action(
                desk,
                "save_as",
                make_change(
                    "nav", branch="London", source=DISABLED_GROUP.replace("pricing", "nav")
                ),
            )
            head = (await send_action(desk, "status"))["files"][0]["head"]
            other = await send_action(
                desk,
                "submit_review",
                make_change("nav", **nav, base=head, title="NAV", reason="Holiday"),
            )
            await send_action(desk, "approve", make_change("nav", **other), voter)
            responses = await asyncio.gather(
                *(
                    desk.post("merge_review", json=make_change(**ref), headers=desk.admin)
                    for ref in refs
                )
            )
            assert sorted(response.status_code for response in responses) == [200, 409]
            loser = refs[
                next(i for i, response in enumerate(responses) if response.status_code == 409)
            ]
            comparison = await send_action(desk, "review", loser)
            assert comparison["revision"] == 2 and comparison["blockers"] == ["needs_votes"]
            await send_action(desk, "approve", make_change(**comparison["reference"]), voter)
            final = await send_action(
                desk, "merge_review", make_change(**comparison["reference"]), desk.admin
            )
            assert final["official"] == 3
            nav_review = await send_action(desk, "review", other)
            assert nav_review["revision"] == 1 and nav_review["approvals"] == ["rates"]

    asyncio.run(merge_prices())


def test_delay_old_checks(tmp_path, monkeypatch):
    """Finish a disabled-group check after the author submitted a broken replacement.

    :param tmp_path: Empty review journal.
    :param monkeypatch: Pause only the first comparison, outside the database lock.
    :returns: None.
    """
    started, release = Event(), Event()
    compare = review_checks.compare_sample

    def delay_check(pair, sample, publications):
        """Coordinate a late response without relying on timing assumptions.

        :param pair: Immutable source pair.
        :param publications: Active calendar sources for the current round.
        :param sample: Business inputs.
        :returns: Real Seeder outcome.
        """
        started.set()
        assert release.wait(15)
        return compare(pair, sample, publications)

    async def resubmit_prices():
        """Observe both attempts through independent HTTP requests.

        :returns: None.
        """
        pending = asyncio.Event()
        finish = review_checks.ReviewChecks.finish_checks

        async def observe_pending(checks):
            """Signal the second commit before waiting on the real serial check lock.

            :param checks: Original review processor.
            :returns: None.
            """
            query = "SELECT count(*) FROM review_checks WHERE status='pending'"
            if checks.db.execute(query).fetchone()[0] == 2:
                pending.set()
            await finish(checks)

        async with open_market(tmp_path) as desk:
            monkeypatch.setattr(review_checks, "compare_sample", delay_check)
            monkeypatch.setattr(review_checks.ReviewChecks, "finish_checks", observe_pending)
            old = asyncio.create_task(propose_prices(desk))
            try:
                assert await asyncio.to_thread(started.wait, 15)
                review = (await send_action(desk, "status"))["reviews"][0]
                saved = await send_action(
                    desk,
                    "save",
                    make_change(version=review["version"], stamp=review["stamp"], source=PRICING),
                )
                new = asyncio.create_task(
                    send_action(
                        desk,
                        "submit_review",
                        make_change(**saved, pr=review["pr"], revision=1, base=review["base"]),
                    )
                )
                await asyncio.wait_for(pending.wait(), 10)
                latest = await send_action(desk, "review", dict(pr=review["pr"]))
                assert latest["revision"] == 2
                assert not new.done()
                assert (
                    desk.store.db.execute(
                        "SELECT count(*) FROM review_checks WHERE status='pending'"
                    ).fetchone()[0]
                    == 2
                )
            finally:
                release.set()
            await old
            result = await send_action(desk, "review", await new)
            assert [r["checks"][0]["status"] for r in result["rounds"]] == ["passed", "failed"]
            assert "failed" in result["blockers"]

    asyncio.run(resubmit_prices())


def test_compare_thresholds(tmp_path):
    """Keep weekend, nonzero exits, paused initial state and upstream threshold changes visible.

    :param tmp_path: Private business templates.
    :returns: None.
    """

    async def compare_prices():
        """Use a Friday close and a Saturday replay with an explicit feed override.

        :returns: None.
        """
        source = (
            PRICING
            + """tasks.prices.initial_state: "Paused"
tasks.prices.expected_exit_codes: [2, 0]
tasks.prices.depends: at_least(1, groups.fx().fix(as_of_date=calendars.ALL_WEEKDAYS.prev_bd(as_of_date)), groups.rates().fix)
"""
        )
        async with open_market(tmp_path) as desk:
            await send_action(desk, "import", make_change(source=source), desk.admin)
            weekend = dict(day="2026-02-07", parameters=dict(portfolio="UK", source="exchange"))
            _, ref = await propose_prices(
                desk,
                source=source.replace("at_least(1", "at_least(2").replace("exchange", "backup"),
                samples=[FRIDAY_CLOSE, weekend],
            )
            detail = await send_action(desk, "review", ref)
            friday, saturday = detail["rounds"][0]["checks"][0]["results"]
            assert friday["after"]["preview"]["parameters"]["source"] == "backup"
            assert saturday["after"]["preview"]["parameters"]["source"] == "exchange"
            assert saturday["after"]["warnings"][0]["day"] == "2026-02-06"
            for side, n in [("before", 1), ("after", 2)]:
                task = saturday[side]["preview"]["tasks"][0]
                assert task["depends"]["n"] == n
                assert task["initial_state"] == "Paused" and task["expected_exit_codes"] == [0, 2]

    asyncio.run(compare_prices())
