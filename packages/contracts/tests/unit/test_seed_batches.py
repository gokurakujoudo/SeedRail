"""Exercise the scheduler-independent handoff for a cash transfer."""

import json
from dataclasses import replace
from datetime import date

import pytest
from seedrail_contracts.seed_batches import SeedBatch, encode_batch, read_batch
from seedrail_contracts.task_definitions import InstanceKey, TaskSpec

DAY = date(2026, 12, 18)
CASH = TaskSpec(
    InstanceKey("settlement.cash", DAY),
    argv=("pay", "CNY"),
    task_id="cash",
    business_calendar="ALL_WEEKDAYS",
    tags=frozenset({"bank", "apac"}),
)
BATCH = SeedBatch(1, "bank-cutoff", DAY, "settlement", "settlement.CNY", "bank.lclcfg", (), (CASH,))


@pytest.mark.parametrize(
    "changes,message",
    [
        ({"format_version": 2}, "version 1"),
        ({"parameters": (("bank", "A"), ("bank", "B"))}, "repeats"),
        ({"tasks": (CASH, replace(CASH, task_id="wire"))}, "cash.*wire"),
        ({"tasks": (replace(CASH, argv=()),)}, "command"),
        ({"as_of_date": date(2026, 12, 17)}, "business date"),
    ],
)
def test_reject_ambiguous_payments(changes, message):
    """Stop a conflicting or incomplete transfer before it reaches the scheduler.

    :param changes: Invalid batch fields.
    :param message: Expected operator diagnostic.
    :returns: None.
    :raises AssertionError: An ambiguous batch becomes publishable.
    """
    with pytest.raises(ValueError, match=message):
        replace(BATCH, **changes)


def test_read_explicit_snapshot(tmp_path):
    """Preserve labels and reject an injected scheduler identifier or duplicate key.

    :param tmp_path: Private transfer workspace.
    :returns: None.
    :raises AssertionError: A caller can smuggle state through the file boundary.
    """
    file = tmp_path / "cutoff.json"
    text = encode_batch(BATCH)
    file.write_text(text, encoding="utf8")
    assert read_batch(file) == BATCH
    raw = json.loads(text)
    task = raw["tasks"][0]
    assert task["tags"] == ["apac", "bank"] and task["expected_exit_codes"] is None
    for key, value in (
        ("execution_id", 91),
        ("task_instance_version", 5),
        ("retries", True),
        ("expected_exit_codes", [True]),
    ):
        task[key] = value
        file.write_text(json.dumps(raw), encoding="utf8")
        with pytest.raises(ValueError, match=key):
            read_batch(file)
        del task[key]
    file.write_text('{"seed_id":"A","seed_id":"B"}', encoding="utf8")
    with pytest.raises(ValueError, match="seed_id.*more than once"):
        read_batch(file)
