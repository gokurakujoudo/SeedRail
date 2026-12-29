"""Exercise upstream calendar disclosures at the folder boundary."""

import asyncio
import json

from config_examples import make_change, open_market, send_action
from review_examples import FRIDAY_CLOSE
from scenarios.template_scenario import PRICING
from seedrail_management.identity.folder_access import DeskIdentity


def test_protect_calendar_versions(tmp_path):
    """Keep published versions out of a downstream reviewer’s desk after revocation.

    :param tmp_path: Local, test-owned Management database and configuration library.
    :returns: None.
    :raises AssertionError: A response leaks a version or erases the underlying evidence.
    """

    async def review_marks():
        """Check the same calendar through the editor, private trials and archived checks.

        :returns: None.
        :raises AssertionError: Calculated dates change with access or shared results lose scope.
        """
        async with open_market(tmp_path) as desk:
            prices = await send_action(desk, "import", make_change(source=PRICING))
            publish = make_change(head=prices["version"], active=True, sequence=0)
            await send_action(desk, "publish", publish)
            folder = await send_action(
                desk, "create_folder", make_change("", name="NAV", parent_id="")
            )
            source = (
                PRICING.replace('"pricing"', '"nav"')
                + """
quotes: groups.pricing(portfolio)
tasks.prices.depends: quotes.prices(as_of_date=quotes.seeder.business_calendar.prev_bd(as_of_date))
"""
            )
            main = await send_action(
                desk, "import", make_change("nav", source=source, folder_id=folder["folder_id"])
            )
            preview = dict(template="nav", version=main["version"], **FRIDAY_CLOSE)
            draft = await send_action(
                desk, "save_as", make_change("nav", source=source, branch="pricing-date")
            )
            submission = make_change(
                "nav",
                **draft,
                base=main["version"],
                title="Check NAV",
                reason="Check pricing date",
                samples=[FRIDAY_CLOSE],
            )
            ref = await send_action(desk, "submit_review", submission)
            trial_body = make_change("nav", **ref, samples=[FRIDAY_CLOSE])
            trial = (await send_action(desk, "simulate_review", trial_body))["results"][0]
            await send_action(desk, "share_trial", make_change("nav", **ref, trial=trial["trial"]))

            token = desk.read
            unrestricted = await send_action(desk, "review", ref, token)
            assert prices["version"] in json.dumps(unrestricted)
            local = DeskIdentity(
                principal="reader",
                rights=[],
                folders={folder["folder_id"]: ["task_group_config_view"]},
            )
            desk.service.sessions.replace_grants(local)
            check = await send_action(desk, "preview", preview, token)
            assert check["preview"]["group"] == 'nav("UK")'
            calendar = check["calendar_sources"][0]
            assert calendar["group"] == 'pricing("UK")' and calendar["restricted"]
            assert calendar["targets"][0]["day"] == "2026-02-05"
            assert {"official", "version", "sequence"}.isdisjoint(calendar)
            private = await send_action(desk, "simulate_review", trial_body, token)
            assert private["results"][0]["after"]["calendar_sources"] == [calendar]
            detail = await send_action(desk, "review", ref, token)
            assert prices["version"] not in json.dumps(detail)
            current = detail["rounds"][0]
            paired = current["checks"][0]["results"][0]
            assert (
                paired["before"]["calendar_sources"]
                == paired["after"]["calendar_sources"]
                == [calendar]
            )
            assert current["events"][0]["data"]["result"]["after"]["calendar_sources"] == [calendar]

            await send_action(
                desk, "publish", make_change(head=prices["version"], active=False, sequence=1)
            )
            missing = await send_action(desk, "preview", preview, token)
            assert missing["unavailable"] == [
                dict(task="prices", template="pricing", reason="restricted")
            ]
            assert (await send_action(desk, "preview", preview))["unavailable"][0][
                "reason"
            ] == "inactive"
            full = await send_action(desk, "review", ref)
            original = full["rounds"][0]["checks"][0]["results"][0]
            assert original["before"]["calendar_sources"][0]["version"] == prices["version"]
            assert original["after"]["calendar_sources"][0]["official"] == 1

    asyncio.run(review_marks())
