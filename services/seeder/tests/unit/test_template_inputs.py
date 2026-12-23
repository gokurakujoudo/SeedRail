"""Check group contracts and calendar boundaries before loading task sections."""

import asyncio
from datetime import datetime

import pytest
from scenarios.template_scenario import MONDAY, PRICING, VALUATION, make_request
from seedrail_seeder.template_inputs import bind_template


@pytest.mark.parametrize(
    "text,params,reason",
    [
        (PRICING.replace('"str"', '"float"', 1), {"portfolio": float("inf")}, "portfolio.*float"),
        (PRICING, {}, "Missing.*portfolio.*str"),
        (PRICING, {"desk": "fx"}, "Unknown.*desk"),
        (PRICING, {"portfolio": 19}, "portfolio.*str"),
        (PRICING.replace('"str"', '"int"', 1), {"portfolio": True}, "portfolio.*int"),
        (
            PRICING.replace("parameters.portfolio.", "parameters.as_of_date."),
            {},
            "as_of_date.*reserved",
        ),
        (
            PRICING + "business_calendar: calendars.ALL_WEEKDAYS\n",
            {},
            "reserved.*business_calendar",
        ),
        (VALUATION.replace("calendar_tables:", "calendars:"), {}, "calendars.*calendar_tables"),
        (VALUATION.replace("bonds", "ALL_DAYS"), {}, "Calendar.*ALL_DAYS"),
        (PRICING.split("tasks.prices.")[0], {}, "tasks"),
        (VALUATION.replace('"2026-12-18":"Holiday",', ""), {}, "Calendar.*bonds"),
        (
            PRICING.replace('"exchange"', "False"),
            {"portfolio": "A", "source": "bank"},
            "source.*str",
        ),
    ],
)
def test_reject_bad_pricing_request(tmp_path, text, params, reason):
    """Reject bad bindings and refuse to infer holidays from absent dates.

    :param tmp_path: Disposable group folder.
    :param text: Group declarations.
    :param params: User inputs.
    :param reason: Expected parameter or calendar diagnostic.
    :returns: None.
    :raises AssertionError: An invalid request reaches task evaluation.
    """
    request = make_request(tmp_path, text, MONDAY, **params)
    with pytest.raises(ValueError, match=reason):
        asyncio.run(bind_template(request))


def test_reject_trading_timestamp(tmp_path):
    """Require an explicit date even when a client provides a midnight timestamp.

    :param tmp_path: Disposable group folder.
    :returns: None.
    :raises AssertionError: A timestamp becomes a business key.
    """
    request = make_request(tmp_path, day=datetime(2026, 12, 18))
    with pytest.raises(ValueError, match="business date"):
        asyncio.run(bind_template(request))
