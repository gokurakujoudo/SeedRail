"""Check parameter types at the command boundary."""

import asyncio

from scenarios.template_scenario import PRICING, make_request
from seedrail_seeder.request_arguments import build_parser, parse_parameters
from seedrail_seeder.task_templates import preview_seed


def test_preserve_account_numbers():
    """Keep leading zeroes and distinguish text account numbers from numeric limits.

    :returns: None.
    :raises AssertionError: Argument parsing silently changes the portfolio or limit.
    """
    args = build_parser(embedded=True).parse_args(
        [
            "--template=nav.lclcfg",
            "--as-of-date=2026-12-18",
            "--param",
            'account="0012"',
            "--param",
            "limit=12",
            "--param",
            "close=false",
        ]
    )
    assert parse_parameters(args.param) == {"account": "0012", "limit": 12, "close": False}


def test_schedule_another_group(tmp_path):
    """Allow today's prices to request the same business date for a separate group.

    :param tmp_path: Private group folder.
    :returns: None.
    :raises AssertionError: A different group is mistaken for recursive self-seeding.
    """
    text = PRICING.replace(
        '["import", source, portfolio, f"{as_of_date}"]',
        '["seedrail-seeder","--template=nav.lclcfg",f"--as-of-date={as_of_date}","--output=nav.json"]',
    )
    request = make_request(tmp_path, text, portfolio="A")
    task = asyncio.run(preview_seed(request)).tasks[0]
    assert task.argv[2] == "--as-of-date=2026-12-18" and not (tmp_path / "nav.json").exists()
