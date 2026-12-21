"""Own all template data for the pricing and fund rollover examples."""

from datetime import date

from seedrail_seeder.template_inputs import SeedRequest

FRIDAY = date(2026, 12, 18)
MONDAY = date(2026, 12, 21)
PRICING = """__LCL_VERSION__: 1
task_group_id: "pricing"
task_instance_id_template: f"{task_group_id}.{task_id}.{portfolio}"
parameters: {"portfolio": {"type":"str"}, "source": {"type":"str","default":"exchange"}}
tasks: ["prices"]
prices.business_calendar: "weekdays"
prices.argv: ["import", source, portfolio, f"{as_of_date}"]
"""
ROLLOVER = (
    PRICING.replace('["prices"]', '["prices","roll"]')
    + """roll.business_calendar: "weekdays"
next_date: business_calendar.next_bd(as_of_date)
roll.argv: seed_next(next_date, f"prices-{next_date}.json")
roll.expected_exit_codes: [0]
"""
)
VALUATION = """__LCL_VERSION__: 1
task_group_id: "nav"
parameters: {"portfolio":{"type":"str","default":"A"}}
task_instance_id_template: f"{task_group_id}.{task_id}.{portfolio}"
tasks: ["stock","bond"]
calendars: {"bonds":{"2026-12-17":"BusinessDay","2026-12-18":"Holiday","2026-12-19":"Holiday","2026-12-20":"Holiday","2026-12-21":"BusinessDay"}}
stock.business_calendar: "weekdays"
bond.business_calendar: "bonds"
previous: business_calendar.prev_bd(as_of_date)
stock.argv: ["stock", portfolio, f"{previous}"]
bond.argv: ["bond", portfolio, f"{previous}"]
stock.not_before: at_time(as_of_date, "09:00+08:00")
stock.deadline: at_time(as_of_date, "10:00+08:00")
stock.timeout: duration(minutes=10)
stock.retries: 2
stock.retry_delay: duration(seconds=30)
stock.expected_exit_codes: [2,0,2]
stock.priority: 5
stock.tags: ["equities","nav"]
stock.cwd: "fund operations"
stock.env: {"FUND":portfolio}
stock.depends: {"rule":"ALL","children":[{"task_instance_id":f"pricing.prices.{portfolio}","as_of_date":previous,"required":"Success"},{"rule":"ANY","children":[{"task_instance_id":"fx.primary","as_of_date":as_of_date},{"task_instance_id":"fx.backup","as_of_date":as_of_date}]}]}
bond.initial_state: "Paused"
bond.expected_exit_codes: []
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
