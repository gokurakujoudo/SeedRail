"""Enforce explicit calendar arguments across independent market tasks."""

import asyncio

import pytest
from scenarios.template_scenario import FRIDAY, MONDAY, PRICING, make_request
from seedrail_contracts.seed_batches import encode_batch, parse_batch
from seedrail_seeder.task_templates import preview_seed


def test_reject_group_date(tmp_path):
    """Keep business dates out of the portfolio identity.

    :param tmp_path: Private pricing configuration.
    :returns: None.
    :raises AssertionError: The group identifier captured a task date.
    """
    source = PRICING.replace(
        "{task_group_template_id}.{portfolio}", "{task_group_template_id}.{as_of_date}"
    )
    with pytest.raises(ValueError, match="task_group_id_template.*as_of_date"):
        asyncio.run(preview_seed(make_request(tmp_path, source, portfolio="UK")))


def test_freeze_weekly_decision(tmp_path):
    """Resolve the Friday condition once and keep its boolean on the wire.

    :param tmp_path: Isolated closing-price template directory.
    :returns: None.
    :raises AssertionError: Weekly closing is skipped on Friday or dispatched on Monday.
    """
    source = (
        PRICING.replace("ALL_WEEKDAYS", "FRIDAYS")
        + """
next_date: (cal, d) -> cal.next_bd(d)
tasks.prices.skip_when: calendars.FRIDAYS.this_or_next_bd(as_of_date) != as_of_date
tasks.prices.not_before: at_time(next_date(calendars.FRIDAYS, as_of_date), "08:00+00:00")
"""
    )
    for day in (FRIDAY, MONDAY):
        request = make_request(tmp_path, source, day, portfolio="UK")
        batch = asyncio.run(preview_seed(request))
        task = batch.tasks[0]
        assert task.skip_when is (day == MONDAY)
        assert task.not_before.date().isoformat() == "2026-12-25"
        assert parse_batch(encode_batch(batch)) == batch


@pytest.mark.parametrize(
    "line,reason",
    [
        ("next_date: business_calendar.next_bd(as_of_date)", "next_date.*task"),
        ('name: f"prices-{as_of_date}"', "name.*as_of_date"),
        ("today: (d) -> as_of_date", "today.*as_of_date"),
        ('tasks.prices.skip_when: "False"', "skip_when"),
        ("tasks.prices.skip_when: 1", "skip_when"),
        ("tasks.prices.skip_when: None", "skip_when"),
    ],
)
def test_reject_ambiguous_schedule(tmp_path, line, reason):
    """Reject captured task inputs and nonboolean weekly conditions.

    :param tmp_path: Isolated closing-price template directory.
    :param line: Additional invalid declaration.
    :param reason: Diagnostic that identifies the declaration.
    :returns: None.
    :raises AssertionError: An invalid closing-price template was accepted.
    """
    request = make_request(tmp_path, PRICING + line, portfolio="UK")
    with pytest.raises(ValueError, match=reason):
        asyncio.run(preview_seed(request))
