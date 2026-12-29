"""Distinguish omitted continuation policy from an explicit unrestricted policy."""

import asyncio
from pathlib import Path

import pytest
from scenarios.template_scenario import PRICING, make_request
from seedrail_seeder.task_templates import preview_seed

POLICY = "seeder.expected_exit_codes: [0]\n"


def test_omitted_continuation_codes(tmp_path: Path) -> None:
    """Resolve default exit codes separately for ordinary tasks and the next trading day.

    :param tmp_path: Private copy of the pricing template.
    :returns: None.
    :raises AssertionError: Removing an explicit zero makes the continuation unrestricted.
    """
    source = PRICING.replace(POLICY, "")
    assert "expected_exit_codes" not in source
    request = make_request(tmp_path, source, portfolio="UK")
    batch = asyncio.run(preview_seed(request))
    assert {spec.task_id: spec.expected_exit_codes for spec in batch.tasks} == {
        "prices": None,
        "seeder": (0,),
    }


@pytest.mark.parametrize("policy", ["[]", "[0, 3]", "None"])
def test_invalid_continuation_codes(tmp_path: Path, policy: str) -> None:
    """Reject unrestricted or broadened continuation policies in the actual template reader.

    :param tmp_path: Isolated test directory.
    :param policy: Proposed continuation acceptance list.
    :returns: None.
    """
    source = PRICING.replace(POLICY, f"seeder.expected_exit_codes: {policy}\n")
    request = make_request(tmp_path, source, portfolio="UK")
    with pytest.raises(ValueError, match="exit code 0"):
        asyncio.run(preview_seed(request))
