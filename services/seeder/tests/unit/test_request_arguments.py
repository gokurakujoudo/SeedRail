"""Check native CLI options at the business request boundary."""

import asyncio

import pytest
from scenarios.template_scenario import PRICING, make_request
from seedrail_seeder.request_arguments import read_request
from seedrail_seeder.task_templates import preview_seed


def test_preserve_account_numbers():
    """Distinguish text account numbers from numeric limits and literal expressions.

    :returns: None.
    :raises AssertionError: An override silently changes the account or evaluates source.
    """
    args = read_request(
        [
            "-a",
            "20261218",
            "-o",
            "template",
            "nav.lclcfg",
            "-o",
            "parameters.account",
            '"0012"',
            "-o",
            "parameters.limit",
            "12",
            "-o",
            "parameters.close",
            "false",
            "-o",
            "parameters.memo",
            "LCL[2+2]",
            "-o",
            "logger.console_level",
            "INFO",
            "-o",
            "parameters.validate",
        ]
    )
    assert args.parameters == {
        "account": "0012",
        "limit": 12,
        "close": False,
        "memo": "LCL[2+2]",
        "validate": True,
    }


@pytest.mark.parametrize(
    "tokens,reason",
    [
        (["-a", "20261218"], "template"),
        (["-a", "20261218", "-o", "template", "nav.lclcfg", "-o", "output"], "output filename"),
        (
            ["-a", "20261218", "-o", "template", "nav.lclcfg", "-o", "portfolio", "A"],
            "Unknown seed override",
        ),
        (["--help"], "--as-of"),
    ],
)
def test_reject_invalid_invocations(tokens, reason):
    """Reject preview-only options and invalid destinations in a scheduled request.

    :param tokens: Native options following the seed command.
    :param reason: Expected diagnostic.
    :returns: None.
    :raises AssertionError: An incomplete invocation becomes a valid Seed request.
    """
    with pytest.raises(ValueError, match=reason):
        read_request(tokens)


def test_schedule_another_group(tmp_path):
    """Allow today's prices to request the same business date for a separate group.

    :param tmp_path: Private group folder.
    :returns: None.
    :raises AssertionError: A different group is mistaken for recursive self-seeding.
    """
    text = PRICING.replace(
        '["import", source, portfolio, f"{as_of_date}"]',
        '["seedrail-seeder","seed","--as-of","20261218","-o","template","nav.lclcfg","-o","output","nav.json"]',
    )
    request = make_request(tmp_path, text, portfolio="A")
    task = asyncio.run(preview_seed(request)).tasks[0]
    assert task.argv[2:4] == ("--as-of", "20261218") and not (tmp_path / "nav.json").exists()
