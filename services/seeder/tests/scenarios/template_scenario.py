"""Own all template data for the pricing and fund rollover examples."""

from datetime import date

from seedrail_seeder.template_inputs import SeedRequest

FRIDAY = date(2026, 12, 18)
MONDAY = date(2026, 12, 21)
PRICING = """__LCL_VERSION__: 1
task_group_template_id: "pricing"
identity_parameters: ["portfolio"]
parameters.portfolio.display_title: "Portfolio"
parameters.portfolio.type: "str"
parameters.source.display_title: "Price feed"
parameters.source.type: "str"
parameters.source.default: "exchange"
tasks.prices.argv: ["import", source, portfolio, f"{as_of_date}"]
seeder.business_calendar: calendars.ALL_WEEKDAYS
seeder.argv: seed_next(next_seeder_date)
seeder.not_before: at_time(as_of_date, "18:00+00:00")
seeder.initial_state: "Paused"
seeder.expected_exit_codes: [0]
"""
ROLLOVER = PRICING
VALUATION = """__LCL_VERSION__: 1
task_group_template_id: "nav"
identity_parameters: ["portfolio"]
parameters.portfolio.type: "str"
parameters.portfolio.default: "A"
calendar_tables: {"bonds":{"2026-12-17":"BusinessDay","2026-12-18":"Holiday","2026-12-19":"Holiday","2026-12-20":"Holiday","2026-12-21":"BusinessDay"}}
previous: (cal, d) -> cal.prev_bd(d)
tasks.stock.argv: ["stock", portfolio, f"{previous(calendars.ALL_WEEKDAYS, as_of_date)}"]
tasks.bond.argv: ["bond", portfolio, f"{previous(calendar_book['bonds'], as_of_date)}"]
tasks.stock.not_before: at_time(as_of_date, "09:00+08:00")
tasks.stock.deadline: at_time(as_of_date, "10:00+08:00")
tasks.stock.timeout: duration(minutes=10)
tasks.stock.retries: 2
tasks.stock.retry_delay: duration(seconds=30)
tasks.stock.expected_exit_codes: [2,0,2]
tasks.stock.priority: 5
tasks.stock.tags: ["equities","nav"]
tasks.stock.cwd: "fund operations"
tasks.stock.env: {"FUND":portfolio}
tasks.stock.depends: groups.pricing(portfolio).prices(as_of_date=previous(calendars.ALL_WEEKDAYS, as_of_date), required=status.Success.Natural) & (groups.fx().primary | groups.fx().backup)
tasks.bond.initial_state: "Paused"
tasks.bond.expected_exit_codes: []
seeder.business_calendar: calendars.ALL_WEEKDAYS
seeder.argv: seed_next(next_seeder_date)
seeder.not_before: at_time(as_of_date, "18:00+00:00")
seeder.initial_state: "Paused"
seeder.expected_exit_codes: [0]
"""


def make_request(folder, text=PRICING, day=FRIDAY, **parameters):
    """Store one temporary template and prepare a valuation request.

    :param folder: Test-owned temporary workspace.
    :param text: Selected trading scenario.
    :param day: Requested business date.
    :param parameters: Literal group arguments.
    :returns: Preview request referencing the private copy.
    :raises OSError: The temporary template cannot be written.
    """
    path = folder / "fund group.lclcfg"
    path.write_text(text, encoding="utf8")
    return SeedRequest(template=path, as_of_date=day, parameters=parameters)
