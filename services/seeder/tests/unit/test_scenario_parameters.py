"""Validate expression bindings before generating any task definitions."""

import asyncio

from scenarios.template_scenario import PRICING
from seedrail_seeder.snapshot_preview import simulate_group


def test_validate_price_expressions():
    """Keep explicit strings literal and reject ambiguous or mistyped inputs.

    :returns: None.
    """

    def inspect_case(expressions):
        """Resolve a Monday portfolio.

        :param expressions: Per-key LCL inputs.
        :returns: A paired-side preview.
        """
        return asyncio.run(
            simulate_group(
                "pricing", PRICING, "2026-02-09", {"source": "A+B"}, expressions=expressions
            )
        )

    assert inspect_case({"portfolio": 'f"P-{as_of_date}"'})["preview"]["parameters"] == {
        "portfolio": "P-2026-02-09",
        "source": "A+B",
    }
    for key, value in [
        ("portfolio", "1+1"),
        ("portfolio", "("),
        ("source", '"other"'),
        ("fund", '"UK"'),
    ]:
        assert inspect_case({key: value}) == dict(error="invalid_expression", parameter=key)
