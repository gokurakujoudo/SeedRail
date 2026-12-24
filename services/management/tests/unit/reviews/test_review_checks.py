"""Keep official evidence separate from exploratory business cases."""

import asyncio
from unittest.mock import Mock

from config_examples import make_change, open_market, send_action
from review_examples import FRIDAY_CLOSE, grant_reviewer, propose_prices, reject_action
from scenarios.template_scenario import PRICING, ROLLOVER
from seedrail_management.reviews import review_checks
from seedrail_management.reviews.review_checks import classify_results, queue_attempt

MONTH_END = dict(day="2026-02-27", parameters={})


def test_share_missing_portfolio(tmp_path):
    """A missing required portfolio on a private trial cannot veto a valid change.

    :param tmp_path: Management journal.
    :returns: None.
    """

    async def compare_prices():
        """Show separate shared evidence, a manual change request and a partial formal failure.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            voter = grant_reviewer(desk)
            source = (
                PRICING
                + 'tasks.prices.depends: {"task_instance_id":"fx","as_of_date":as_of_date}\n'
            )
            _, ref = await propose_prices(desk, source=source, samples=[FRIDAY_CLOSE, MONTH_END])
            detail = await send_action(desk, "review", ref)
            assert detail["checks"] == "partial"
            checks = detail["rounds"][0]["checks"][0]["results"]
            assert checks[0]["after"]["warnings"][0]["target"] == "fx"
            assert checks[1]["after"]["error"] == "invalid_group_preview"
            await send_action(desk, "approve", make_change(**ref), voter)
            await reject_action(desk, "simulate_review", make_change(**ref), "date_required")
            trial = await send_action(
                desk, "simulate_review", make_change(**ref, samples=[MONTH_END]), voter
            )
            assert trial["results"][0]["after"]["error"] == "invalid_group_preview"
            key = dict(**ref, trial=trial["results"][0]["trial"])
            await reject_action(desk, "share_trial", make_change(**key), "unknown_trial")
            await reject_action(desk, "request_changes", make_change(**key), "unknown_trial", voter)
            assert len((await send_action(desk, "review", ref))["rounds"][0]["events"]) == 1
            for _ in range(2):
                await send_action(desk, "share_trial", make_change(**key), voter)
            shared = await send_action(desk, "review", ref)
            assert not shared["blockers"] and len(shared["rounds"][0]["events"]) == 2
            await send_action(desk, "request_changes", make_change(**key), voter)
            assert (await send_action(desk, "review", ref))["requests"] == ["rates"]
            await send_action(desk, "approve", make_change(**ref), voter)
            await reject_action(desk, "withdraw", make_change(**key), "unexpected_trial", voter)
            assert (await send_action(desk, "review", ref))["approvals"] == ["rates"]
            await reject_action(
                desk, "merge_review", make_change(**ref), "failure_reason_required", desk.admin
            )
            await send_action(
                desk,
                "merge_review",
                make_change(**ref, message="All live portfolios supply a code."),
                desk.admin,
            )
            assert (
                "portfolios"
                in (await send_action(desk, "review", ref))["rounds"][0]["events"][-1]["data"][
                    "message"
                ]
            )

    asyncio.run(compare_prices())


def test_block_bad_graph(tmp_path, monkeypatch):
    """Keep a duplicated instance key fatal even when a normal business case passes.

    :param tmp_path: Empty Management journal.
    :param monkeypatch: Simulate a temporary subprocess failure.
    :returns: None.
    """

    async def inspect_graph():
        """Restore pending checks after a simulated service outage.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            _, ref = await propose_prices(
                desk,
                source=(
                    ROLLOVER
                    + 'tasks.other.task_instance_id_template: f"{task_group_id}.prices"\ntasks.other.argv: ["price"]\n'
                ),
                samples=[FRIDAY_CLOSE],
            )
            result = (await send_action(desk, "review", ref))["rounds"][0]["checks"][0]["results"][
                0
            ]
            assert result["after"]["error"] == "duplicate_instance_key"
            assert classify_results([result, dict(after={})]) == "failed"
            await reject_action(
                desk, "approve", make_change(**ref), "checks_required", grant_reviewer(desk)
            )
            _, missing = await propose_prices(desk, "Paris", source=PRICING)
            assert (await send_action(desk, "review", missing))["checks"] == "failed"
            with monkeypatch.context() as patch:
                fail_storage = Mock(side_effect=OSError("Storage offline"))

                patch.setattr(review_checks, "run_preview", fail_storage)
                await send_action(desk, "retry_checks", make_change(**ref))
                assert (await send_action(desk, "review", ref))["rounds"][0]["checks"][1][
                    "status"
                ] == "failed"
            with desk.store.db:
                queue_attempt(desk.store.db, **ref)
        async with open_market(tmp_path) as desk:
            await desk.service.run_cycle()
            assert (await send_action(desk, "review", ref))["rounds"][0]["checks"][2][
                "status"
            ] == "failed"

    asyncio.run(inspect_graph())
