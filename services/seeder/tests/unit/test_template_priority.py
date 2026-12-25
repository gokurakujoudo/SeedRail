"""Exercise priority expressions for the pricing template and its next-day Seeder."""

import asyncio

import pytest
from scenarios.template_scenario import PRICING, make_request
from seedrail_contracts.seed_batches import encode_batch, parse_batch
from seedrail_seeder.task_templates import preview_seed


def test_freeze_portfolio_priority(tmp_path):
    """Use expression results, including zero, and reject malformed offline values.

    :param tmp_path: Isolated portfolio group files.
    :returns: None.
    :raises AssertionError: The Seeder and the Scheduler disagree on dispatch precedence.
    """
    first = asyncio.run(preview_seed(make_request(tmp_path, PRICING, portfolio="A")))
    assert {item.priority for item in first.tasks} == {3000}
    adjusted = PRICING + "tasks.prices.priority: 5000 + 4999\nseeder.priority: 0\n"
    batch = asyncio.run(preview_seed(make_request(tmp_path, adjusted, portfolio="A")))
    assert {item.task_id: item.priority for item in batch.tasks} == {"prices": 9999, "seeder": 0}
    raw = encode_batch(batch)
    assert parse_batch(raw) == batch
    for value in ("true", "-1", "10000", "0.25", '"4000"'):
        with pytest.raises(ValueError, match="priority"):
            parse_batch(raw.replace('"priority": 9999', '"priority": ' + value))


@pytest.mark.parametrize("line", ["seeder.priority: 10000", "tasks.prices.priority: False"])
def test_reject_unsupported_priority(tmp_path, line):
    """Reject invalid values during template preview before creating a Seed.

    :param tmp_path: Test-owned template directory.
    :param line: Invalid field in the business command or continuation.
    :returns: None.
    :raises AssertionError: The invalid value is accepted by the evaluator.
    """
    with pytest.raises(ValueError, match="priority"):
        asyncio.run(preview_seed(make_request(tmp_path, PRICING + line, portfolio="A")))
