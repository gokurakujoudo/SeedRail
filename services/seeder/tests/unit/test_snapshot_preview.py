"""Check transitive input isolation and disabled group behavior."""

import asyncio
import io
import json
import sys
from types import SimpleNamespace

import pytest
from scenarios.template_scenario import PRICING, ROLLOVER, VALUATION
from seedrail_seeder.group_switch import read_switch
from seedrail_seeder.snapshot_preview import serve_preview, simulate_changes


def test_trace_business_sources(monkeypatch):
    """Follow two nested shared overrides while keeping rendered paths private.

    :param monkeypatch: Simulated binary IPC streams.
    :returns: None.
    """
    group = "groups/prices.lclcfg"
    feed = "common/fee.lclcfg"
    definition = ROLLOVER.replace(
        'parameters.source.default: "exchange"', 'using "../common/market.lclcfg"'
    )
    base = {
        group: definition,
        feed: '__LCL_VERSION__: 1\nparameters.source.default: "exchange"\n',
        "common/market.lclcfg": '__LCL_VERSION__: 1\nusing "fee.lclcfg"\n',
    }
    data = dict(
        files=base | {feed: base[feed].replace("exchange", "backup")},
        base=base,
        selected=group,
        day="2026-02-09",
        parameters={"portfolio": "A"},
    )
    with monkeypatch.context() as patch:
        stream = io.BytesIO()
        patch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(json.dumps(data).encode())))
        patch.setattr(sys, "stdout", SimpleNamespace(buffer=stream))
        serve_preview()
    response = json.loads(stream.getvalue())
    assert response["affected"] == ["pricing"]
    assert feed in response["groups"]["pricing"]["reads"]
    assert "backup" in str(response["preview"]) and "<snapshot>" in str(response["preview"])
    assert "seedrail-snapshot-" not in str(response)
    assert response["preview"]["tasks"][1]["expected_exit_codes"] is None


def test_disable_incomplete_group(tmp_path):
    """Only check the switch and identity even when the old task cannot resolve.

    :param tmp_path: Test template root.
    :returns: None.
    """
    path = "groups/pricing.lclcfg"
    header = '__LCL_VERSION__: 1\ntask_group_template_id: "pricing"\n'
    disabled = header + 'enabled: False\nusing "gone.lclcfg"\ntasks.close.argv: unavailable\n'
    result = asyncio.run(simulate_changes({path: disabled}, {path: PRICING}))
    assert result["groups"]["pricing"]["enabled"] is False and "preview" not in result
    for extra in ["enabled: 1", "enabled: flag", "enabled: True\nenabled: False"]:
        source = tmp_path / "group.lclcfg"
        source.write_text(header + extra)
        with pytest.raises(ValueError):
            read_switch(source)
    for files in [
        {},
        {path: VALUATION},
        {path: PRICING, "groups/copy.lclcfg": PRICING},
        {path: PRICING.replace("pricing", "renamed")},
    ]:
        with pytest.raises(ValueError):
            asyncio.run(simulate_changes(files, {path: PRICING}))


def test_preserve_forked_groups():
    """Keep groups added by another author and require a preview even on a full revert.

    :returns: None.
    """
    path = "groups/pricing.lclcfg"
    main = {path: PRICING}
    parent = {path: PRICING.replace("exchange", "secondary")}
    assert asyncio.run(simulate_changes(main, main, parent=parent))["affected"] == ["pricing"]
    with pytest.raises(ValueError, match="Disable a group"):
        asyncio.run(simulate_changes({}, {}, parent=parent))


def test_quote_integral_weight():
    """Recover a whole-number JSON weight using the declared floating-point type.

    :returns: None.
    """
    path = "groups/portfolio.lclcfg"
    tree = {path: PRICING + 'parameters.weight.type: "float"\n'}
    report = asyncio.run(
        simulate_changes(tree, {}, path, "2026-02-09", {"portfolio": "B", "weight": 1})
    )
    assert type(report["preview"]["parameters"]["weight"]) is float


def test_reject_shared_switch():
    """A shared declaration must not silently disable a production template.

    :returns: None.
    """
    files = {
        "groups/pricing.lclcfg": PRICING + 'using "../common/shared.lclcfg"\n',
        "common/shared.lclcfg": "__LCL_VERSION__: 1\nenabled: False\n",
    }
    with pytest.raises(ValueError, match="local group"):
        asyncio.run(simulate_changes(files, {}))
