"""Keep exact account identifiers and signed quote adjustments across editor previews."""

import asyncio
import json

from config_examples import make_change, open_market, send_action
from management_examples import issue_header


def test_preview_large_account(tmp_path):
    """Preview a portfolio whose numeric identity cannot round-trip through JavaScript.

    :param tmp_path: Test-owned version database.
    :returns: None.
    :raises AssertionError: The editor loses a digit, signed zero, or the canonical group key.
    """

    async def preview_quotes():
        """Compare the default book to the next account in an adjacent ledger.

        :returns: None.
        :raises AssertionError: A rounded parameter is submitted or displayed.
        """
        async with open_market(tmp_path) as desk:
            source = """__LCL_VERSION__: 1
task_group_template_id: "pricing"
identity_parameters: ["account", "spread"]
parameters.account.type: "int"
parameters.account.default: 9007199254740993
parameters.spread.type: "float"
parameters.spread.default: -0.0
parameters.desk.type: "str"
parameters.desk.default: "London"
tasks.quotes.argv: ["check-adjustment", f"{account}", f"{spread}", desk]
seeder.business_calendar: calendars.ALL_WEEKDAYS
seeder.argv: seed_next(next_seeder_date)
seeder.not_before: at_time(as_of_date, "18:00+00:00")
"""
            row = await send_action(desk, "import", make_change(source=source))
            key = dict(template="pricing", version=row["version"])
            form = await send_action(desk, "check", key, desk.read)
            assert form["parameters"]["account"]["default_literal"] == "9007199254740993"
            assert "default_literal" not in form["parameters"]["desk"]
            await send_action(
                desk, "publish", make_change(head=row["version"], active=True, sequence=0)
            )
            operator = issue_header(desk.store, "london", ["task_execute"])
            fields = await desk.get("http://market/v1/seeders/fields", params=key, headers=operator)
            assert fields.raise_for_status().json()["parameters"] == form["parameters"]
            assert form["parameters"]["spread"]["default_literal"] == "-0.0"
            body = dict(key, day="2026-12-14", expressions={"spread": "-0.0"})
            sample = await send_action(desk, "preview", body, desk.read)
            assert sample["preview"]["group"] == "pricing(9007199254740993, -0.0)"
            assert json.loads(sample["parameter_json"]) == sample["preview"]["parameters"]
            assert "-0.0" in sample["parameter_json"]
            assert "9007199254740993" in sample["parameter_json"]
            body["expressions"]["account"] = "9007199254740995"
            changed = await send_action(desk, "preview", body, desk.read)
            assert changed["preview"]["group"] == "pricing(9007199254740995, -0.0)"
            assert changed["preview"]["tasks"][0]["argv"][1] == "9007199254740995"
            body["parameters"] = {"account": 42}
            rejected = await send_action(desk, "preview", body, desk.read)
            assert rejected == dict(error="invalid_expression", parameter="account")

    asyncio.run(preview_quotes())
