"""Check the single rolling instruction on an independently priced portfolio."""

import asyncio

import pytest
from scenarios.template_scenario import PRICING, make_request
from seedrail_seeder.task_templates import preview_seed
from seedrail_seeder.template_inputs import bind_template


def test_explain_obsolete_price_calendar(tmp_path):
    """Reject the retired task field while loading the parameter form.

    :param tmp_path: Private market configuration directory.
    :returns: None.
    :raises AssertionError: A trader gets a valid form for an unusable template.
    """
    old = PRICING + "tasks.prices.business_calendar: calendars.ALL_WEEKDAYS\n"
    with pytest.raises(
        ValueError, match=r"tasks\.prices\.business_calendar.*seeder\.business_calendar"
    ):
        asyncio.run(bind_template(make_request(tmp_path, old, portfolio="UK")))


@pytest.mark.parametrize(
    "field",
    [
        'seeder.env: {"X":"1"}',
        "tasks.prices.business_calendar: calendars.FRIDAYS",
        "seeder.extra.argv: []",
        "seeder.argv: []",
        "tasks.seeder.argv: []",
    ],
)
def test_reject_duplicate_rollovers(tmp_path, field):
    """Require one group-level continuation and reject former calendar fields.

    :param tmp_path: Private portfolio directory.
    :param field: Conflicting declaration.
    :returns: None.
    :raises AssertionError: An obsolete or nested declaration becomes executable.
    """
    with pytest.raises(ValueError, match="calendar|seeder"):
        asyncio.run(preview_seed(make_request(tmp_path, PRICING + field, portfolio="A")))


@pytest.mark.parametrize("days", [30, 31])
def test_limit_early_start(tmp_path, days):
    """Check the inclusive 30-day scheduling horizon.

    :param tmp_path: Private market files.
    :param days: Number of days before the business date.
    :returns: None.
    :raises AssertionError: A distant date starts without a waiting period.
    """
    source = PRICING.replace("at_time(as_of_date,", f"at_time(as_of_date - duration(days={days}),")
    request = make_request(tmp_path, source, portfolio="A")
    if days == 30:
        assert asyncio.run(preview_seed(request)).tasks[-1].not_before
    else:
        with pytest.raises(ValueError, match="30 days"):
            asyncio.run(preview_seed(request))


def test_reject_stalled_date(tmp_path):
    """Stop a calendar that does not advance the business date.

    :param tmp_path: Private storage for one pricing day.
    :returns: None.
    :raises AssertionError: A continuation can request its own date.
    """
    from seedrail_seeder.task_templates import build_command

    bound = asyncio.run(bind_template(make_request(tmp_path, portfolio="HK")))
    with pytest.raises(ValueError, match="after 2026-12-18"):
        build_command(bound, bound.request.as_of_date)


def test_require_continuation(tmp_path):
    """Do not register an enabled group without a next date.

    :param tmp_path: Temporary quote configuration.
    :returns: None.
    :raises AssertionError: Missing continuation is silently accepted.
    """
    source = "\n".join(line for line in PRICING.splitlines() if not line.startswith("seeder."))
    with pytest.raises(ValueError, match="seeder.argv"):
        asyncio.run(preview_seed(make_request(tmp_path, source, portfolio="A")))
