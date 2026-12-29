"""Review two competing changes to the same pricing file across a restart."""

import asyncio

from config_examples import make_change, open_market, send_action
from management_examples import issue_header
from scenarios.template_scenario import PRICING


def test_merge_parallel_feeds(tmp_path):
    """Require a fresh vote when switching feeds would undo a timing correction.

    :param tmp_path: Isolated Management journal.
    :returns: None.
    """

    async def review_prices():
        """Exercise the HTTP boundary with the real Seeder evaluator.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            main = await send_action(desk, "import", make_change(source=PRICING), desk.admin)
            voter = issue_header(desk.store, "ops-review", ["task_group_config_approval"])
            merger = issue_header(desk.store, "publisher", ["task_group_config_approval"])
            refs = []
            for branch, source in [
                (
                    "close",
                    PRICING + 'tasks.prices.not_before: at_time(as_of_date, "09:30+08:00")\n',
                ),
                ("backup", PRICING.replace("exchange", "backup")),
            ]:
                draft = await send_action(
                    desk, "save_as", make_change(branch=branch, source=source)
                )
                submission = make_change(
                    **draft,
                    base=main["version"],
                    title=branch,
                    activate=branch == "close",
                    reason="London close",
                    samples=[dict(day="2026-02-06", parameters=dict(portfolio="A"))],
                )
                ref = await send_action(desk, "submit_review", submission)
                refs.append(ref)
                await send_action(desk, "approve", make_change(**ref), voter)
            old = make_change(**refs[1])
            request = make_change(**refs[0])
            receipt = await send_action(desk, "merge_review", request, merger)
            assert receipt["official"] == 2
            assert (await send_action(desk, "status"))["files"][0]["active"]
            assert (await desk.post("merge_review", json=old, headers=merger)).status_code == 409
        async with open_market(tmp_path) as desk:
            assert await send_action(desk, "merge_review", request, merger) == receipt
            report = await send_action(desk, "review", dict(pr=refs[1]["pr"]))
            assert report["revision"] == 2 and report["approvals"] == []
            assert report["rounds"][0]["events"][0]["action"] == "approve"
            check = report["rounds"][1]["checks"][0]["results"][0]
            assert check["before"]["preview"]["parameters"]["source"] == "exchange"
            assert check["after"]["preview"]["parameters"]["source"] == "backup"
            assert check["before"]["preview"]["tasks"][0]["not_before"]
            assert not check["after"]["preview"]["tasks"][0]["not_before"]
            ref = report["reference"]
            await send_action(desk, "approve", make_change(**ref), voter)
            merged = await send_action(desk, "merge_review", make_change(**ref), merger)
            assert merged["official"] == 3
            catalog = await send_action(desk, "status")
            assert not catalog["files"][0]["active"]
            assert (
                desk.store.db.execute("SELECT version FROM seed_publications").fetchone()[0]
                == receipt["version"]
            )
            assert [v["official"] for v in catalog["versions"]] == [3, 2, 1]
            assert not desk.store.db.execute("SELECT 1 FROM requests").fetchone()

    asyncio.run(review_prices())
