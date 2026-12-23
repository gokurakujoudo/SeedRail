"""Exercise isolated portfolio simulations with no repository-wide dependencies."""

import asyncio
import io
import json
import sys
from types import SimpleNamespace

import pytest
from scenarios.template_scenario import PRICING, ROLLOVER, VALUATION
from seedrail_seeder.snapshot_preview import serve_preview, simulate_group


def test_render_rollover(monkeypatch):
    """Check the Friday rollover without exposing a host path or emitting a Seed.

    :param monkeypatch: Replace only the private JSON pipe.
    :returns: None.
    """
    request = dict(
        template="pricing", source=ROLLOVER, day="2026-02-06", parameters={"portfolio": "HK"}
    )
    stream = io.BytesIO()
    with monkeypatch.context() as patch:
        patch.setattr(
            sys, "stdin", SimpleNamespace(buffer=io.BytesIO(json.dumps(request).encode()))
        )
        patch.setattr(sys, "stdout", SimpleNamespace(buffer=stream))
        serve_preview()
    report = json.loads(stream.getvalue())
    assert report["preview"]["group"] == "pricing.HK"
    tasks = report["preview"]["tasks"]
    assert "20260209" in tasks[0]["argv"] and "<snapshot>" in str(tasks)
    assert "seedrail-snapshot-" not in str(report)
    assert tasks[1]["expected_exit_codes"] is None
    assert report["preview"]["parameters"]["source"] == "exchange"


def test_check_identity():
    """Keep one group identity across saves and reject dependencies on other files.

    :returns: None.
    """
    for text in [
        PRICING.replace("pricing", "renamed"),
        PRICING + 'using "../shared.lclcfg"\n',
        VALUATION.replace('"nav"', '"pricing"'),
        PRICING + "enabled: 1\n",
        PRICING + "enabled: True\nenabled: False\n",
        PRICING + "enabled: flag\n",
    ]:
        with pytest.raises(ValueError):
            asyncio.run(simulate_group("pricing", text))
    broken = '__LCL_VERSION__: 1\ntask_group_template_id: "pricing"\nenabled: False\ntasks.bad.argv: unknown\n'
    assert asyncio.run(simulate_group("pricing", broken)) == {"enabled": False, "parameters": {}}
    assert asyncio.run(simulate_group("pricing", PRICING, header_only=True)) == {
        "enabled": True,
        "parameters": {},
    }
    form = asyncio.run(simulate_group("pricing", PRICING))
    assert form["enabled"] and "portfolio" in form["parameters"] and "preview" not in form


def test_quote_integral_weight():
    """Restore the declared floating-point type after browser number serialization.

    :returns: None.
    """
    source = PRICING + 'parameters.weight.type: "float"\n'
    report = asyncio.run(
        simulate_group("pricing", source, "2026-02-09", {"portfolio": "B", "weight": 1})
    )
    assert type(report["preview"]["parameters"]["weight"]) is float
