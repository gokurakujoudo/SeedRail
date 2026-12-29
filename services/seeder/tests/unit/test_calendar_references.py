"""Exercise frozen cross-market business dates and manual registration scope."""

import asyncio
from dataclasses import replace
from datetime import date

import pytest
from scenarios.template_scenario import PRICING, make_request
from seedrail_seeder.group_references import CalendarContext, render_group
from seedrail_seeder.snapshot_preview import simulate_group
from seedrail_seeder.task_templates import preview_seed
from test_dependency_expressions import CLOSE

LONDON = PRICING.replace(
    "calendars.ALL_WEEKDAYS", "calendars.ALL_WEEKDAYS.minus(calendars.FRIDAYS)"
).replace('parameters.source.default: "exchange"', "")
PREVIOUS = CLOSE.replace(
    "seeder.business_calendar.prev_bd", "quotes.seeder.business_calendar.prev_bd"
)
MARKET = dict(source=LONDON, version="london-v3", sequence=4, official=3)


def test_compare_market_publications(tmp_path):
    """Use only the upstream identities, even when the data source is required.

    :param tmp_path: Private pricing and valuation sources.
    :returns: None.
    :raises AssertionError: A calendar lookup falls back to the consumer or a stale version.
    """
    request = make_request(tmp_path, PREVIOUS, date(2026, 12, 14), portfolio="UK")
    with pytest.raises(ValueError, match="Management"):
        asyncio.run(preview_seed(request))
    market = CalendarContext({"pricing": MARKET})
    batch = asyncio.run(preview_seed(replace(request, context=market)))
    assert batch.tasks[1].depends.children[1].target.as_of_date == date(2026, 12, 10)
    assert market.observations['pricing("UK")']["version"] == "london-v3"
    assert "source" not in repr(market)
    report = asyncio.run(
        simulate_group(
            "valuation",
            PREVIOUS,
            "2026-12-14",
            dict(portfolio="UK"),
            publications={"pricing": dict(MARKET, source=PRICING, version="london-v2")},
            task_names=["mark"],
        )
    )
    assert report["calendar_sources"][0]["version"] == "london-v2"
    assert len(report["preview"]["tasks"]) == 1
    assert report["warnings"][-1]["day"] == "2026-12-11"


@pytest.mark.parametrize(
    "active", [{}, {"pricing": dict(MARKET, source=LONDON + "enabled: False\n")}]
)
def test_skip_unavailable_calendars(active):
    """Skip only cases that genuinely need a missing active calendar.

    :param active: Missing or disabled London group.
    :returns: None.
    :raises AssertionError: An unrelated selected task fails or a missing date is guessed.
    """
    result = asyncio.run(
        simulate_group(
            "valuation", PREVIOUS, "2026-12-14", dict(portfolio="UK"), publications=active
        )
    )
    assert result["error"] == "upstream_unavailable" and result["groups"] == ["pricing"]
    assert result["unavailable"] == [
        dict(template="pricing", task="mark", reason="disabled" if active else "missing")
    ]
    report = asyncio.run(
        simulate_group(
            "valuation",
            PREVIOUS,
            "2026-12-14",
            dict(portfolio="UK"),
            publications=active,
            task_names=["load"],
        )
    )
    assert report["preview"]["tasks"][0]["task_id"] == "load"


def test_preserve_identity_literals():
    """Distinguish type changes, quotes, escaped characters and argument boundaries.

    :returns: None.
    :raises AssertionError: A literal creates a collision.
    """
    for args in (("",), ("A, B", "C"), ("A", "B, C"), ('a"b',), ("a\\b",)):
        assert render_group("rates", args).startswith('rates("')
    assert len({render_group("rates", (v,)) for v in [1, "1", True, "True", 1.0]}) == 5
    assert render_group("rates", ()) == "rates()"
    with pytest.raises(ValueError, match="scalar"):
        render_group("rates", ([],))


@pytest.mark.parametrize("selection", [(), ("missing",), ("load", "load")])
def test_reject_empty_scopes(tmp_path, selection):
    """Refuse invalid task lists before a registration reaches Scheduler.

    :param tmp_path: Isolated templates.
    :param selection: Invalid names selected on the desk.
    :returns: None.
    :raises AssertionError: A malformed partial batch is emitted.
    """
    request = make_request(tmp_path, CLOSE, portfolio="UK")
    with pytest.raises(ValueError, match="distinct"):
        asyncio.run(preview_seed(replace(request, task_names=selection)))


@pytest.mark.parametrize(
    "source,args",
    [
        (LONDON, ()),
        (LONDON, (7,)),
        (LONDON + 'using "../prices.lclcfg"\n', ("UK",)),
        (PRICING.replace("calendars.ALL_WEEKDAYS", "123"), ("UK",)),
    ],
)
def test_reject_calendar_sources(source, args):
    """Keep invalid upstream inputs separate from a genuinely inactive publication.

    :param source: Upstream configuration.
    :param args: Identity values supplied by the caller.
    :returns: None.
    :raises AssertionError: Bad identity, external imports or scalar calendars are accepted.
    """
    ctx = CalendarContext({"pricing": dict(MARKET, source=source)})
    with pytest.raises(ValueError):
        asyncio.run(ctx.read_calendar("pricing", args, date(2026, 12, 14)))
    assert not ctx.unavailable


def test_keep_previous_export(tmp_path):
    """Leave a valid file untouched if an indirect calendar call requires Management.

    :param tmp_path: Isolated export directory.
    :returns: None.
    :raises AssertionError: The local CLI guessed a calendar or wrote a file.
    """
    from seedrail_seeder.seed_command import run_command

    previous = (
        PREVIOUS.replace(
            "quotes.seeder.business_calendar.prev_bd(as_of_date)",
            "previous(quotes.seeder.business_calendar,as_of_date)",
        )
        + "previous: (cal,day) -> cal.prev_bd(day)\n"
    )
    path = make_request(tmp_path, previous).template
    export = tmp_path / "friday.json"
    export.write_text("accepted on Friday")
    args = [
        "seed",
        "--as-of",
        "20261214",
        "-o",
        "template",
        str(path),
        "-o",
        "parameters.portfolio",
        "UK",
        "-o",
        "output",
        str(export),
    ]
    assert run_command(args) != 0
    assert export.read_text() == "accepted on Friday"


def test_match_calendar_fallback():
    """Use the original stem for date calculation in both range and single-day requests.

    :returns: None.
    :raises AssertionError: A temporary filename changes the calendar.
    """
    text = CLOSE.replace(
        "calendars.ALL_WEEKDAYS",
        'calendars.ALL_WEEKDAYS if task_group_template_id == "fund" else calendars.FRIDAYS',
    )
    report = asyncio.run(
        simulate_group(
            "fund",
            text,
            "2026-12-14",
            {"portfolio": "UK"},
            history_end="2026-12-15",
            task_names=["load"],
        )
    )
    assert [d["preview"]["date"] for d in report["days"]] == ["2026-12-14", "2026-12-15"]
    with pytest.raises(ValueError, match="business_calendar"):
        asyncio.run(
            simulate_group(
                "fund",
                CLOSE.replace("calendars.ALL_WEEKDAYS", "1"),
                "2026-12-14",
                {"portfolio": "UK"},
                task_names=["load"],
            )
        )


def test_block_private_lookup():
    """Keep the interpreter protocol separate from a reference to a trading task.

    :returns: None.
    :raises AssertionError: An implementation attribute is exposed as a task name.
    """
    from seedrail_seeder.group_references import GroupCatalog

    group = GroupCatalog(date(2026, 12, 14))["fund"]("UK")
    with pytest.raises(AttributeError):
        asyncio.run(group.resolve_attribute("__dict__", safe=False, span=None))


@pytest.mark.parametrize(
    "edge",
    [
        "tasks.check",
        "tasks.mark",
        "at_least(1, tasks.mark, tasks.prices)",
    ],
)
def test_block_cycle_before_waiver(edge):
    """Prevent an unavailable market calendar from concealing a provable local cycle.

    :param edge: A separate cycle or one sharing a field with a missing date.
    :returns: None.
    :raises AssertionError: An independently verifiable cycle can bypass formal checks.
    """
    source = (
        PREVIOUS
        + """
tasks.check.argv: ["check"]
tasks.prices.argv: ["quotes"]
tasks.check.depends: tasks.load
tasks.load.depends: CHOICE
"""
    ).replace("CHOICE", edge)
    if edge.startswith("at_least"):
        source = source.replace(
            "tasks.load(required=status.Success) & quotes.fix(", "at_least(1, quotes.fix("
        ).replace(".prev_bd(as_of_date))", ".prev_bd(as_of_date)), tasks.load)")
    with pytest.raises(ValueError, match="cycle"):
        asyncio.run(
            simulate_group("valuation", source, "2026-12-14", dict(portfolio="UK"), publications={})
        )


@pytest.mark.parametrize(
    "condition",
    [
        "at_least(3, FIX, tasks.load)",
        "FIX | tasks.unknown",
        "FIX & None",
        'quotes.fix(as_of_date=quotes.seeder.business_calendar.prev_bd(as_of_date),required="Success")',
        "quotes.fix(as_of_date=quotes.seeder.business_calendar.prev_bd(as_of_date),bd=-1)",
    ],
)
def test_reject_malformed_siblings(condition):
    """A failed upstream date cannot excuse another malformed condition.

    :param condition: An invalid threshold, missing task, or empty condition.
    :returns: None.
    :raises AssertionError: The market could receive an exception for an unrelated defect.
    """
    leaf = "quotes.fix(as_of_date=quotes.seeder.business_calendar.prev_bd(as_of_date))"
    source = PREVIOUS.replace(
        "tasks.load(required=status.Success) & " + leaf, condition.replace("FIX", leaf)
    )
    with pytest.raises(ValueError, match="mark"):
        asyncio.run(
            simulate_group("valuation", source, "2026-12-14", dict(portfolio="UK"), publications={})
        )
