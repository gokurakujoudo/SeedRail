"""Exercise exclusive timing with real LCL previews and deterministic clocks."""

import asyncio
from itertools import count

import pytest
from lclang.config import document_parser, load_config
from lclang.lang import Frame
from scenarios.template_scenario import PRICING
from seedrail_seeder.snapshot_preview import simulate_group
from seedrail_seeder.stage_timings import StageTimings


def test_nested_timings():
    """Charge synchronous and interleaved time once, even after failure.

    :returns: None.
    """
    times = StageTimings(iter([10, 12, 15, 23, 31, 35]).__next__)
    with times.measure_stage("outer"):
        with times.measure_stage("inner"):
            pass
        with pytest.raises(ValueError), times.measure_stage("invalid"):
            int("invalid")
    assert times.elapsed == {"outer": 14, "inner": 3, "invalid": 8}
    assert times.counts == {"outer": 1, "inner": 1, "invalid": 1}
    overlap = StageTimings(iter([0, 1, 3, 7]).__next__)
    left = overlap.measure_stage("first")
    right = overlap.measure_stage("second")
    left.__enter__()
    right.__enter__()
    left.__exit__(None, None, None)
    right.__exit__(None, None, None)
    assert overlap.elapsed == {"first": 1, "second": 6}


def test_frame_cache(tmp_path):
    """Only entering a definition body counts as evaluation.

    :param tmp_path: Temporary single-file LCL source.
    :returns: None.
    """
    source = tmp_path / "price.lclcfg"
    source.write_text("__LCL_VERSION__: 1\nprice: 17\n", encoding="utf8")
    probe = StageTimings()

    async def read_values():
        """Look up an identical value three times across two frames.

        :returns: None.
        """
        config = await load_config(source)
        async with config.to_frame() as first:
            assert await first.get("price") == await first.get("price") == 17
            assert probe.counts["evaluate"] == 1
            assert probe.counts["reevaluate"] == 0
        async with config.to_frame() as second:
            assert await second.get("price") == 17

    with probe.trace_lcl():
        asyncio.run(read_values())
    assert probe.counts["evaluate"] == probe.counts["reevaluate"] == 1


def test_preview_stages():
    """Exclude cached reads and count evaluations when a new date reuses the AST.

    :returns: None.
    """
    source = PRICING.replace('["import", source, portfolio', '["import", source, portfolio, source')
    request = dict(
        template="pricing",
        source=source,
        day="2026-02-06",
        expressions={"portfolio": '"secret_value"'},
        history_end="2026-02-09",
    )
    expected = asyncio.run(simulate_group(**request))
    parser = document_parser.parse_document
    original = Frame.evaluate_definition
    times = StageTimings(count(1).__next__)
    with times.trace_lcl():
        assert asyncio.run(simulate_group(**request)) == expected
    assert document_parser.parse_document is parser
    assert Frame.evaluate_definition is original
    assert times.counts["parse"] == 3
    assert times.counts["input_frame"] >= 2
    assert times.counts["parse_expression"] > 0
    assert times.counts["reevaluate"] > 0
    assert all(
        times.elapsed[key] > 0
        for key in (
            "parse",
            "parse_expression",
            "expand",
            "validate",
            "frame",
            "evaluate",
            "reevaluate",
            "expression",
        )
    )
    assert "secret_value" not in str(times.elapsed + times.counts)


def test_invalid_stages():
    """Retain the same error and release diagnostic hooks after a rejected template.

    :returns: None.
    """
    parser = document_parser.parse_document
    probe = StageTimings()
    with pytest.raises(ValueError), probe.trace_lcl():
        asyncio.run(simulate_group(template="pricing", source="enabled: True\nenabled: True"))
    assert document_parser.parse_document is parser
    assert probe.counts == {"parse": 1}
