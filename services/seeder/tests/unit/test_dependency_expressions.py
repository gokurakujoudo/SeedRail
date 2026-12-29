"""Check market publications against independent pricing and valuation calendars."""

import asyncio
from datetime import date

import pytest
from scenarios.template_scenario import make_request
from seedrail_contracts.task_definitions import DependencyRule, InstanceKey
from seedrail_seeder.task_templates import preview_seed

CLOSE = """__LCL_VERSION__: 1
identity_parameters: ["portfolio"]
parameters.portfolio.type: "str"
parameters.source.type: "str"
parameters.source.default: "primary"
quotes: groups.pricing(portfolio)
tasks.mark.argv: ["mark", portfolio, source]
tasks.mark.depends: tasks.load(required=status.Success) & quotes.fix(as_of_date=seeder.business_calendar.prev_bd(as_of_date))
tasks.load.argv: ["load"]
seeder.argv: seed_next(next_seeder_date)
seeder.business_calendar: calendars.ALL_WEEKDAYS
seeder.not_before: at_time(as_of_date, "18:00+00:00")
"""


def test_resolve_closing_dates(tmp_path):
    """Resolve Monday's references before any external publication exists.

    :param tmp_path: Private directory for a group without an explicit ID.
    :returns: None.
    :raises AssertionError: Local roles, typed parameters, or dates are lost.
    """
    batch = asyncio.run(
        preview_seed(make_request(tmp_path, CLOSE, date(2026, 12, 14), portfolio="UK"))
    )
    assert batch.task_group_id == 'fund group("UK")'
    assert [item.key.task_instance_id for item in batch.tasks] == [
        'fund group("UK").load',
        'fund group("UK").mark',
        'fund group("UK").seeder',
    ]
    condition = batch.tasks[1].depends
    assert condition.rule == DependencyRule.ALL
    local, remote = condition.children
    assert local.target == batch.tasks[0].key and local.required == "SuccessGroup"
    assert remote.target == InstanceKey('pricing("UK").fix', date(2026, 12, 11))


def test_refuse_calendar_leak(tmp_path):
    """Prevent a vendor switch from silently shifting Friday settlement.

    :param tmp_path: Private templates.
    :returns: None.
    :raises AssertionError: A runtime choice changes the business calendar.
    """
    text = CLOSE.replace(
        "seeder.business_calendar: calendars.ALL_WEEKDAYS",
        """
choose: (v) -> calendars.FRIDAYS if source == v else calendars.ALL_WEEKDAYS
policy: choose("primary")
seeder.business_calendar: policy""",
    )
    with pytest.raises(ValueError, match="seeder.business_calendar.*policy.*choose.*source"):
        asyncio.run(preview_seed(make_request(tmp_path, text, portfolio="UK")))


@pytest.mark.parametrize("suffix", ["", ".minus(calendars.FRIDAYS)"])
def test_reject_scoped_calendar_parameter(tmp_path, suffix):
    """Block an indirect runtime switch in a named desk calendar.

    :param tmp_path: Isolated fund calendar and template.
    :param suffix: Optional method applied to the named calendar.
    :returns: None.
    :raises AssertionError: A non-identity value affects the next handoff date.
    """
    text = CLOSE.replace(
        "seeder.business_calendar: calendars.ALL_WEEKDAYS",
        'rules.calendar: calendars.ALL_WEEKDAYS if source == "primary" else calendars.FRIDAYS\n'
        + "seeder.business_calendar: rules.calendar"
        + suffix,
    )
    with pytest.raises(ValueError, match=r"seeder\.business_calendar.*rules\.calendar.*source"):
        asyncio.run(preview_seed(make_request(tmp_path, text, portfolio="UK")))

    # A sibling definition may still read the runtime parameter for a command.
    independent = text.replace("rules.calendar:", "rules.vendor:").replace(
        "seeder.business_calendar: rules.calendar",
        'rules.calendar: calendars.ALL_WEEKDAYS if portfolio == "UK" else calendars.FRIDAYS\n'
        "seeder.business_calendar: rules.calendar",
    )
    result = asyncio.run(preview_seed(make_request(tmp_path, independent, portfolio="UK")))
    assert result.task_group_id == 'fund group("UK")'


def test_count_price_conditions(tmp_path):
    """Retain two votes on Friday while combining overlapping outcome selectors only once.

    :param tmp_path: Private portfolio configuration.
    :returns: None.
    :raises AssertionError: Dependencies were deduplicated or reordered.
    """
    from seedrail_seeder.template_formatting import format_template

    text = CLOSE.replace("groups.pricing(portfolio)", 'groups["market-close"](portfolio)')
    expr = "at_least(2, quotes.close(as_of_date=calendars.ALL_WEEKDAYS.prev_bd(as_of_date),required=[status.Success, status.Success.Natural]), quotes.close(as_of_date=calendars.FRIDAYS.prev_bd(as_of_date)), tasks.load(required=status.Failure.ExitCode))"
    text = text.replace(text.split("tasks.mark.depends: ")[1].splitlines()[0], expr)
    text = text.replace('["mark", portfolio, source]', "tasks.load.argv")
    formatted = format_template(text)["source"]
    assert format_template(formatted)["source"] == formatted
    for day in (14, 15):
        request = make_request(tmp_path, formatted, date(2026, 12, day), portfolio="UK")
        task = asyncio.run(preview_seed(request)).tasks[1]
        assert task.argv == ("load",)
        first, second, third = task.depends.children
        assert (first.target == second.target) == (day == 14)
        assert second.target.task_instance_id == 'market-close("UK").close'
        assert first.required == ("Success", "ManuallySucceeded") and third.required == "Failure"


@pytest.mark.parametrize(
    "condition",
    [
        "tasks.unknown",
        "tasks.load(bd=-1)",
        'tasks.load(as_of_date="2026-12-11")',
        "tasks.load(as_of_date=None)",
        "tasks.load(required=[])",
        'tasks.load(required=["Success"])',
        'tasks.load(required="Success")',
        "tasks.load(required=status.Running)",
        "tasks.load | 5",
        "exactly(3,tasks.load)",
        "groups.pricing(portfolio).fix.argv",
        'groups[""]().fix',
        '{"task_instance_id":"old", "as_of_date":as_of_date}',
    ],
)
def test_refuse_incomplete_quotes(tmp_path, condition):
    """Reject malformed market citations without silently accepting today's close.

    :param tmp_path: Isolated valuation template.
    :param condition: Invalid expression, selector or superseded format.
    :returns: None.
    :raises AssertionError: An incomplete candidate would quietly pass.
    """
    text = CLOSE.replace(CLOSE.split("tasks.mark.depends: ")[1].splitlines()[0], condition)
    with pytest.raises(ValueError, match="mark"):
        asyncio.run(preview_seed(make_request(tmp_path, text, portfolio="UK")))


def test_prevent_short_circuit():
    """Reject implicit truth tests that would discard an alternative quote.

    :returns: None.
    :raises AssertionError: Boolean conversion releases a task.
    """
    from seedrail_contracts.template_fields import DependencyTarget
    from seedrail_seeder.dependency_expressions import DependencyExpression, read_condition

    assert read_condition(None) is None
    with pytest.raises(ValueError, match="Boolean"):
        bool(
            DependencyExpression(
                DependencyTarget(task_instance_id="close", as_of_date=date(2026, 12, 14))
            )
        )


@pytest.mark.parametrize(
    "policy",
    [
        "settings: rules\nseeder.business_calendar: settings.market",
        "choose: (book) -> book.market\nseeder.business_calendar: choose(rules)",
    ],
)
def test_refuse_calendar_namespace_leak(tmp_path, policy):
    """Reject a runtime vendor hidden behind a market calendar namespace.

    :param tmp_path: Private valuation template.
    :param policy: Local alias or function receiving the desk rule namespace.
    :returns: None.
    :raises AssertionError: A vendor silently changes a group's business calendar.
    """
    text = CLOSE.replace(
        "seeder.business_calendar: calendars.ALL_WEEKDAYS",
        'rules.market: calendars.ALL_WEEKDAYS if source == "primary" else calendars.FRIDAYS\n'
        + policy,
    )
    with pytest.raises(ValueError, match="seeder.business_calendar.*source"):
        asyncio.run(preview_seed(make_request(tmp_path, text, portfolio="UK")))


def test_use_one_seeder_calendar(tmp_path):
    """A Monday mark must use the same Friday holiday as the group's Seeder.

    :param tmp_path: Private valuation template.
    :returns: None.
    :raises AssertionError: The task asking for the calendar changed its business day.
    """
    text = CLOSE.replace(
        "seeder.business_calendar: calendars.ALL_WEEKDAYS",
        "rules.vendor: source\n"
        'rules.market: calendars.ALL_WEEKDAYS.minus(calendars.FRIDAYS) if task_id == "seeder" else calendars.ALL_WEEKDAYS\n'
        "settings: rules\nseeder.business_calendar: settings.market",
    )
    request = make_request(tmp_path, text, date(2026, 12, 14), portfolio="UK")
    task = asyncio.run(preview_seed(request)).tasks[1]
    assert task.depends.children[1].target.as_of_date == date(2026, 12, 10)
