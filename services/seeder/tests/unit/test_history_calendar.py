"""Check business-day traversal without requiring a published configuration."""

import asyncio

import pytest
from scenarios.template_scenario import PRICING
from seedrail_seeder.snapshot_preview import simulate_group


def test_preview_calendar_range():
    """Use a complete end date and fail the entire range on a bad parameter.

    :returns: None.
    :raises AssertionError: A failed business day disappears silently.
    """
    business = dict(day="2026-02-06", history_end="2026-02-09", parameters=dict(portfolio="uk"))
    with pytest.raises(ValueError, match="business_calendar"):
        asyncio.run(
            simulate_group("pricing", PRICING.replace("calendars.ALL_WEEKDAYS", "42"), **business)
        )
    changing = {"source": '"main" if as_of_date.day == 6 else 2'}
    invalid = asyncio.run(simulate_group("pricing", PRICING, **business, expressions=changing))
    assert invalid["error"] == "invalid_expression"
