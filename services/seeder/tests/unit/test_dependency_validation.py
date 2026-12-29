"""Require known valuation cycles to stay visible when a market has no calendar."""

import asyncio

import pytest
from seedrail_seeder.snapshot_preview import simulate_group
from test_calendar_references import PREVIOUS


@pytest.mark.parametrize(
    "trigger,cycle",
    [
        ('portfolio == "UK"', True),
        ('portfolio == "US"', False),
        ("quotes.seeder.business_calendar.prev_bd(as_of_date) < as_of_date", False),
    ],
)
def test_check_active_cycle(trigger, cycle):
    """An unavailable foreign calendar must not hide a cycle in the selected branch.

    :param trigger: Desk condition selecting a combination of pricing prerequisites.
    :param cycle: Whether the current inputs prove the local cycle exists.
    :returns: None.
    :raises AssertionError: A confirmed cycle can be waived as a missing publication.
    """
    edge = PREVIOUS.split("tasks.mark.depends: ")[1].splitlines()[0]
    leaf = edge.split(" & ")[1]
    selected = f"({edge}) if {trigger} else {leaf}"
    source = PREVIOUS.replace(edge, selected) + "tasks.load.depends: tasks.mark\n"
    run = simulate_group("valuation", source, "2026-12-14", dict(portfolio="UK"), publications={})
    if cycle:
        with pytest.raises(ValueError, match="cycle"):
            asyncio.run(run)
    else:
        assert asyncio.run(run)["groups"] == ["pricing"]


@pytest.mark.parametrize("rule", ["month_end", "rules.month_end"])
def test_check_named_prerequisites(rule):
    """Keep the local prerequisite in a shared month-end rule.

    :param rule: Direct alias or a named rule in a desk namespace.
    :returns: None.
    :raises AssertionError: Naming the rule lets a valuation cycle pass.
    """
    edge = PREVIOUS.split("tasks.mark.depends: ")[1].splitlines()[0]
    close = edge.replace("prev_bd(as_of_date)", 'prev_bd(parse_ymd("20261214"))')
    source = PREVIOUS.replace(edge, rule) + f"{rule}: {close}\ntasks.load.depends: tasks.mark\n"
    with pytest.raises(ValueError, match="cycle"):
        asyncio.run(
            simulate_group("valuation", source, "2026-12-14", dict(portfolio="UK"), publications={})
        )


@pytest.mark.parametrize(
    "call,rule,cycle",
    [
        ("month_end(as_of_date)", "(d) -> tasks.load & FIX", True),
        ("rules.close(as_of_date)", "(d) -> tasks.load & FIX", True),
        ("month_end(as_of_date)", "(d) -> (tasks.load & FIX) if d.day == 14 else FIX", True),
        ("month_end(as_of_date)", "(d) -> (tasks.load & FIX) if d.day == 15 else FIX", False),
    ],
)
def test_check_pricing_function(call, rule, cycle):
    """Check only the dependencies actually used by a dated closing rule.

    :param call: Function call in the valuation task.
    :param rule: Date parameter and market prerequisites.
    :param cycle: Whether today's fixing creates a known cycle.
    :returns: None.
    :raises AssertionError: A known cycle passes or a dormant rule blocks a waiver.
    """
    edge = PREVIOUS.split("tasks.mark.depends: ")[1].splitlines()[0]
    fix = (
        "quotes.fix(as_of_date=quotes.seeder.business_calendar.prev_bd(d),required=status.Success)"
    )
    source = PREVIOUS.replace(edge, call) + (
        f"{call.split('(')[0]}: {rule.replace('FIX', fix)}\ntasks.load.depends: tasks.mark\n"
    )
    run = simulate_group("valuation", source, "2026-12-14", dict(portfolio="UK"), publications={})
    if cycle:
        with pytest.raises(ValueError, match="cycle"):
            asyncio.run(run)
    else:
        assert asyncio.run(run)["groups"] == ["pricing"]


@pytest.mark.parametrize("reference", ["quotes.fix", "closing_price"])
def test_defer_valid_requirement(reference):
    """Allow a missing calendar for a valid typed reference or local pricing function.

    :param reference: A direct market price or a wrapper that asks for the same outcome.
    :returns: None.
    :raises AssertionError: A missing upstream calendar conceals or changes a typed outcome.
    """
    source = PREVIOUS.replace("quotes.fix(", f"{reference}(required=status.Success, ") + (
        "closing_price: (required, as_of_date) -> quotes.fix(required=required, as_of_date=as_of_date)\n"
    )
    report = asyncio.run(
        simulate_group("valuation", source, "2026-12-14", dict(portfolio="UK"), publications={})
    )
    assert report["unavailable"] == [dict(template="pricing", task="mark", reason="missing")]


@pytest.mark.parametrize("rule", ["closing", "closing()"])
def test_reject_recursive_rule(rule):
    """A missing fixing must not allow a rule to depend on itself.

    :param rule: A recursive alias or a function that re-enters itself.
    :returns: None.
    :raises AssertionError: Validation failed to recognize recursive pricing rules.
    """
    edge = PREVIOUS.split("tasks.mark.depends: ")[1].splitlines()[0]
    fix = edge.split(" & ")[1].replace("prev_bd(as_of_date)", 'prev_bd(parse_ymd("20261214"))')
    prefix = "() -> " if rule.endswith("()") else ""
    source = PREVIOUS.replace(edge, rule) + f"closing: {prefix}{fix} & {rule}\n"
    with pytest.raises(ValueError, match="recursive dependency rule"):
        asyncio.run(
            simulate_group("valuation", source, "2026-12-14", dict(portfolio="UK"), publications={})
        )
