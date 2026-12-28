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
    broken = (
        PRICING
        + "seeder.depends: groups.fx().fix(as_of_date=groups.fx().seeder.business_calendar.prev_bd(as_of_date))\n"
    )
    preview = asyncio.run(simulate_group("pricing", broken, **business, publications={}))
    assert [t["task_id"] for t in preview["days"][0]["preview"]["tasks"]] == ["prices"]


def test_pin_market_identity():
    """Keep a single market calendar while permitting day-specific quote sources.

    :returns: None.
    :raises AssertionError: One range silently changes calendar owners.
    """
    business = dict(day="2026-02-06", history_end="2026-02-09")
    choices = {"portfolio": '"UK" if as_of_date.day == 6 else "FR"'}
    result = asyncio.run(simulate_group("pricing", PRICING, **business, expressions=choices))
    assert result == {"error": "identity_changed"}
    choices = {"portfolio": '"UK"', "source": '"exchange" if as_of_date.day == 6 else "backup"'}
    report = asyncio.run(simulate_group("pricing", PRICING, **business, expressions=choices))
    assert [r["preview"]["parameters"]["source"] for r in report["days"]] == ["exchange", "backup"]


def test_track_market_sources():
    """Give Friday and Monday a distinct execution for each independent portfolio.

    :returns: None.
    :raises AssertionError: A vendor switch creates a third group or reuses the wrong definition.
    """
    from seedrail_contracts.seed_series import identify_series

    ids = set()
    for portfolio, source in [("UK", "exchange"), ("FR", "exchange"), ("UK", "backup")]:
        result = asyncio.run(
            simulate_group(
                "pricing",
                PRICING,
                "2026-02-06",
                dict(portfolio=portfolio, source=source),
                history_end="2026-02-09",
            )
        )
        runs = [r["preview"] for r in result["days"]]
        assert [r["date"] for r in runs] == ["2026-02-06", "2026-02-09"]
        for run in runs:
            ids.add(identify_series(run["group"]))
            assert run["group"] == f'pricing("{portfolio}")'
            assert run["tasks"][0]["argv"][1] == source
            assert run["tasks"][0]["key"]["task_instance_id"] == run["group"] + ".prices"
    assert len(ids) == 2


def test_roll_market_calendar():
    """Follow each business day's continuation after a Monday calendar change.

    :returns: None.
    :raises AssertionError: Friday's old calendar incorrectly registers a Tuesday.
    """
    source = PRICING.replace(
        "calendars.ALL_WEEKDAYS",
        "calendars.ALL_WEEKDAYS if as_of_date.day < 9 else calendars.WEDNESDAYS",
    )
    result = asyncio.run(
        simulate_group(
            "pricing", source, "2026-02-06", dict(portfolio="UK"), history_end="2026-02-11"
        )
    )
    assert [r["preview"]["date"] for r in result["days"]] == [
        "2026-02-06",
        "2026-02-09",
        "2026-02-11",
    ]
