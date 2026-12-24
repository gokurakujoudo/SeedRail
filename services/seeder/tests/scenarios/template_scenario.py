"""Own all template data for the pricing and fund rollover examples."""

from datetime import date

from seedrail_seeder.template_inputs import SeedRequest

FRIDAY = date(2026, 12, 18)
MONDAY = date(2026, 12, 21)
PRICING = """__LCL_VERSION__: 1
task_group_template_id: "pricing"
task_group_id_template: f"{task_group_template_id}.{portfolio}"
parameters.portfolio.display_title: "Portfolio"
parameters.portfolio.type: "str"
parameters.source.display_title: "Price feed"
parameters.source.type: "str"
parameters.source.default: "exchange"
tasks.prices.task_instance_id_template: f"{task_group_id}.{task_id}"
tasks.prices.business_calendar: calendars.ALL_WEEKDAYS
tasks.prices.argv: ["import", source, portfolio, f"{as_of_date}"]
"""
ROLLOVER = (
    PRICING
    + """tasks.next_day_seeder.task_instance_id_template: f"{task_group_id}.{task_id}"
tasks.next_day_seeder.business_calendar: calendars.ALL_WEEKDAYS
next_date: (cal, d) -> cal.next_bd(d)
tasks.next_day_seeder.argv: seed_next(next_date(business_calendar, as_of_date), f"prices-{next_date(business_calendar, as_of_date)}.json")
tasks.next_day_seeder.expected_exit_codes: [0]
"""
)
VALUATION = """__LCL_VERSION__: 1
task_group_template_id: "nav"
task_group_id_template: f"{task_group_template_id}.{portfolio}"
parameters.portfolio.type: "str"
parameters.portfolio.default: "A"
calendar_tables: {"bonds":{"2026-12-17":"BusinessDay","2026-12-18":"Holiday","2026-12-19":"Holiday","2026-12-20":"Holiday","2026-12-21":"BusinessDay"}}
tasks.stock.task_instance_id_template: f"{task_group_id}.{task_id}"
tasks.stock.business_calendar: calendars.ALL_WEEKDAYS
tasks.bond.task_instance_id_template: f"{task_group_id}.{task_id}"
tasks.bond.business_calendar: "bonds"
previous: (cal, d) -> cal.prev_bd(d)
tasks.stock.argv: ["stock", portfolio, f"{previous(business_calendar, as_of_date)}"]
tasks.bond.argv: ["bond", portfolio, f"{previous(business_calendar, as_of_date)}"]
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
tasks.stock.depends: {"rule":"ALL","children":[{"task_instance_id":f"pricing.{portfolio}.prices","as_of_date":previous(business_calendar, as_of_date),"required":"Success"},{"rule":"ANY","children":[{"task_instance_id":"fx.primary","as_of_date":as_of_date},{"task_instance_id":"fx.backup","as_of_date":as_of_date}]}]}
tasks.bond.initial_state: "Paused"
tasks.bond.expected_exit_codes: []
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
