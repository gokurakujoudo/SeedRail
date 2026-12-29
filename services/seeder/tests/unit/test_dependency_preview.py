"""Keep known candidate edges visible even when a different task cannot run."""

import asyncio

from scenarios.template_scenario import PRICING
from seedrail_seeder.snapshot_preview import simulate_group


def test_inspect_partial_graph():
    """Retain sibling candidates while an external calendar or independent rule fails.

    :returns: None.
    """
    source = (
        PRICING
        + """
quotes: groups.vendor(portfolio)
tasks.mark.argv: missing_command
tasks.mark.depends: tasks.prices | quotes.load(as_of_date=quotes.seeder.business_calendar.prev_bd(as_of_date))
tasks.invalid.argv: ["post"]
tasks.invalid.depends: tasks.nonexistent
tasks.send.argv: ["send"]
tasks.send.depends: tasks.prices if portfolio == "HK" else None
seeder.depends: tasks.send
"""
    )
    request = dict(
        template="pricing", source=source, day="2026-12-21", parameters={"portfolio": "UK"}
    )
    view = asyncio.run(simulate_group(**request, graph_only=True, publications={}))
    assert view["incomplete"] == ["invalid", "mark"]
    assert view["parents"] == {
        "prices": [],
        "mark": [dict(task_instance_id='pricing("UK").prices', as_of_date=request["day"])],
        "invalid": [],
        "send": [],
        "seeder": [dict(task_instance_id='pricing("UK").send', as_of_date=request["day"])],
    }
    assert "missing_command" not in str(view)
    plan = asyncio.run(simulate_group(**request, task_names=["prices"], publications={}))
    assert [t["task_id"] for t in plan["preview"]["tasks"]] == ["prices"]
