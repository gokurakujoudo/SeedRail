"""Resolve task calendars, dates, commands and dependencies for independent portfolios."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from scenarios.template_scenario import FRIDAY, MONDAY, PRICING, ROLLOVER, VALUATION, make_request
from seedrail_contracts.task_definitions import DependencyRule, InstanceKey, TaskState
from seedrail_seeder.task_templates import preview_seed


def test_count_settlement_days(tmp_path):
    """Keep the same T+1 for Monday after Friday and Tuesday after Monday.

    :param tmp_path: Private configuration folder.
    :returns: None.
    """
    source = (
        PRICING
        + 'tasks.prices.not_before: at_time(calendars.ALL_WEEKDAYS.next_bd(as_of_date),"10:00+00:00")\n'
    )
    for day, target in ((FRIDAY, MONDAY), (MONDAY, MONDAY + timedelta(days=1))):
        request = make_request(tmp_path, source, day, portfolio="UK")
        batch = asyncio.run(preview_seed(request))
        assert (str(target), 1, False) in batch.business_offsets
        assert (str(day - timedelta(days=7)), -5, False) in batch.business_offsets
        assert (str(day + timedelta(days=7)), 5, False) in batch.business_offsets
        if day == FRIDAY:
            assert ("2026-12-19", 0, True) in batch.business_offsets
    invalid = source.replace("{task_group_id}.{task_id}", "{task_group_id}.{as_of_date}")
    with pytest.raises(ValueError):
        asyncio.run(preview_seed(make_request(tmp_path, invalid, FRIDAY, portfolio="UK")))
    far = source.replace("calendars.ALL_WEEKDAYS.next_bd(as_of_date)", 'parse_ymd("20421218")')
    batch = asyncio.run(preview_seed(make_request(tmp_path, far, FRIDAY, portfolio="UK")))
    assert not any(day.startswith("2042") for day, _, _ in batch.business_offsets)


def test_render_market_calendars(tmp_path):
    """Use Friday for equities and Thursday for bonds after the bond-market holiday.

    :param tmp_path: Temporary group directory.
    :returns: None.
    :raises AssertionError: Calendars, worker policies or dependency order leak across tasks.
    """
    request = make_request(tmp_path, VALUATION, MONDAY)
    batch = asyncio.run(preview_seed(request))
    assert batch.parameters == (("portfolio", "A"),)
    bond, stock = (t for t in batch.tasks if t.task_id != "seeder")
    assert bond.argv == ("bond", "A", "2026-12-17") and bond.initial_state == TaskState.PAUSED
    assert bond.expected_exit_codes is None and bond.not_before is None
    assert stock.argv == ("stock", "A", "2026-12-18") and stock.expected_exit_codes == (0, 2)
    assert stock.not_before == datetime(2026, 12, 21, 1, tzinfo=UTC)
    assert stock.deadline == datetime(2026, 12, 21, 2, tzinfo=UTC)
    assert stock.timeout == timedelta(minutes=10) and stock.retry_delay == timedelta(seconds=30)
    assert (stock.priority, stock.retries, stock.tags) == (5, 2, {"equities", "nav"})
    assert stock.env == (("FUND", "A"),) and stock.cwd == "fund operations"
    price, fx = stock.depends.children
    assert (
        price.target == InstanceKey("pricing.A.prices", FRIDAY)
        and price.required == TaskState.SUCCESS
    )
    assert fx.rule == DependencyRule.ANY and fx.children[1].target == InstanceKey(
        "fx.backup", MONDAY
    )


def test_isolate_portfolios(tmp_path):
    """Evaluate two overlapping requests without interpreting an argument as source.

    :param tmp_path: Temporary group directory.
    :returns: None.
    :raises AssertionError: A request inherits another portfolio or an expression runs.
    """
    request = make_request(tmp_path, portfolio="A")
    literal = 'f"{as_of_date}"'
    second = replace(request, parameters={"portfolio": "B", "source": literal})

    async def render_portfolios():
        """Share only the configuration file across concurrent calls.

        :returns: Two separately normalized snapshots.
        """
        return await asyncio.gather(preview_seed(request), preview_seed(second))

    a, b = asyncio.run(render_portfolios())
    assert a.tasks[0].argv == ("import", "exchange", "A", "2026-12-18")
    assert b.tasks[0].argv == ("import", literal, "B", "2026-12-18")
    assert b.tasks[0].key.task_instance_id == "pricing.B.prices"
    assert a.seed_id != b.seed_id and a == asyncio.run(preview_seed(request))


@pytest.mark.parametrize(
    "text,reason",
    [
        (PRICING.replace("calendars.ALL_WEEKDAYS", '"tokyo"'), "seeder.*2026-12-18.*tokyo"),
        (PRICING.replace('f"{task_group_id}.{task_id}"', "42"), "string ID"),
        (PRICING.replace('f"{task_group_id}.{task_id}"', '"  "'), "nonblank"),
        (
            (
                ROLLOVER
                + 'tasks.other.task_instance_id_template: f"{task_group_id}.prices"\ntasks.other.argv: ["price"]\n'
            ),
            "prices.*other.*both render",
        ),
        (
            ROLLOVER.replace("seed_next(next_seeder_date)", "seed_next(as_of_date)"),
            "seed_next",
        ),
        (
            PRICING.replace(
                '["import", source, portfolio, f"{as_of_date}"]', '["seedrail-seeder"]'
            ),
            "template",
        ),
        (
            PRICING.replace(
                '["import", source, portfolio, f"{as_of_date}"]',
                '["seedrail-seeder","seed","-o","template","fund group.lclcfg","--as-of","20261221"]',
            ),
            "seed_next",
        ),
        (
            PRICING.replace(
                '["import", source, portfolio, f"{as_of_date}"]',
                '["seedrail-seeder","seed","-o","template","fund group.lclcfg","--as-of","20261218","-o","output","x"]',
            ),
            "seed_next",
        ),
        (
            PRICING.replace(
                '["import", source, portfolio, f"{as_of_date}"]',
                '["seedrail-seeder","seed","-o","template","fund group.lclcfg","--as-of","20261221","-o","output","x","--as-of","20261218"]',
            ),
            "duplicate as-of",
        ),
        (
            PRICING.replace(
                '["import", source, portfolio, f"{as_of_date}"]',
                '["seedrail-seeder","seed","-o","template","fund group.lclcfg","--as-of","20261221","-o","output","x"]',
            ),
            "seed_next",
        ),
        (PRICING + "tasks.prices.expected_exit_codes: [True]\n", "expected_exit_codes"),
        (PRICING + "tasks.prices.typo: 12\n", "typo"),
        (PRICING + 'tasks.prices.not_before: at_time(as_of_date,"09:00")\n', "time zone"),
        (
            PRICING
            + 'tasks.prices.depends: {"task_instance_id":tasks.prices.task_instance_id_template,"as_of_date":as_of_date}\n',
            "cycle",
        ),
        (
            VALUATION.replace('"2026-12-17":"BusinessDay","2026-12-18":"Holiday",', ""),
            "bond",
        ),
    ],
)
def test_reject_invalid_task(tmp_path, text, reason, monkeypatch):
    """Reject invalid task policies before any Seed file can be produced.

    :param tmp_path: Temporary group directory.
    :param text: Invalid trading configuration.
    :param reason: Expected source or operator context.
    :param monkeypatch: Limit relative paths to the private directory.
    :returns: None.
    :raises AssertionError: Invalid configuration becomes executable.
    """
    monkeypatch.chdir(tmp_path)
    request = make_request(tmp_path, text, portfolio="A")
    with pytest.raises(ValueError, match=reason):
        asyncio.run(preview_seed(request))
    assert not list(tmp_path.glob("*.json"))
