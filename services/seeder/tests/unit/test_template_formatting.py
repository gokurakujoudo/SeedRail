"""Use real group definitions to compare original and formatted Seed results."""

import asyncio
import io
import json
import sys
from types import SimpleNamespace

import pytest
from scenarios.template_scenario import FRIDAY, MONDAY, VALUATION, make_request
from seedrail_seeder import template_formatting
from seedrail_seeder.snapshot_preview import serve_preview
from seedrail_seeder.task_templates import preview_seed
from seedrail_seeder.template_formatting import format_template


@pytest.mark.parametrize("day,fund", [(FRIDAY, "沪港通"), (MONDAY, "UK")])
def test_preserve_market_results(tmp_path, day, fund):
    """Keep calendar, priorities, dependencies, tagged argv and order through wrapping.

    :param tmp_path: Disposable market workspace.
    :param day: Friday or the next trading day.
    :param fund: Non-sensitive portfolio identifier.
    :returns: None.
    :raises AssertionError: The reformatted NAV template changes a generated task.
    """
    market = VALUATION.replace("priority: 5", "priority: 1+4")
    market = market.replace("calendar_book['bonds']", "calendars.ALL_WEEKDAYS")
    text = format_template(market)["source"]
    assert text != market and text == format_template(text)["source"]
    assert max(map(len, text.splitlines())) <= 100
    assert "tasks.stock.priority: 1 + 4" in text
    assert (
        text.index("seeder.argv") < text.index("tasks.stock.argv") < text.index("tasks.bond.argv")
    )
    before = asyncio.run(preview_seed(make_request(tmp_path, market, day=day, portfolio=fund)))
    after = asyncio.run(preview_seed(make_request(tmp_path, text, day=day, portfolio=fund)))
    assert before == after


def test_group_declarations():
    """Keep manual lines, literal punctuation, CRLF, metadata and adjacent comments.

    :returns: None.
    :raises AssertionError: Formatting alters a literal, splits a pair or loses a comment.
    """
    source = r"""# NAV
__LCL_VERSION__: 1
# vendor
tasks.vendor.argv:["quotes",\ # source
 "源#1:港股",f"{portfolio}: {as_of_date}"] # keep
tasks.backup.argv:["fallback"]
# time
seeder.not_before:at_time(as_of_date,"07:20+08:00")
parameters.portfolio.type:"str"
desk!:  -1
prior:(cal,d)->cal.prev_bd(d)
task_group_template_id : "pricing"
parameters.feed.type:"int"
parameters.portfolio.default:"UK"
tasks.vendor.priority:  5
"""
    result = format_template(source.replace("\n", "\r\n"))["source"]
    assert (
        result
        == r"""# NAV
__LCL_VERSION__: 1
task_group_template_id: "pricing"

parameters.portfolio.type: "str"
parameters.portfolio.default: "UK"
parameters.feed.type: "int"

desk!: -1
prior: (cal, d) -> cal.prev_bd(d)

# time
seeder.not_before: at_time(as_of_date, "07:20+08:00")

# vendor
tasks.vendor.argv: ["quotes", \  # source
    "源#1:港股", f"{portfolio}: {as_of_date}"]  # keep
tasks.vendor.priority: 5

tasks.backup.argv: ["fallback"]
""".replace("\n", "\r\n")
    )
    assert format_template(result)["source"] == result


@pytest.mark.parametrize(
    "source,issue,line",
    [
        ("feed: 1\nfeed!: 2", "duplicate", 2),
        ('task_group_template_id: "fx"\nusing "rules.lclcfg"', "external", 2),
        ("# HK\ntasks.hk.argv: [", "syntax", 2),
    ],
)
def test_preserve_incomplete_source(source, issue, line):
    """Block ambiguous drafts without returning any replacement text.

    :param source: Unfinished market draft.
    :param issue: Reason to leave the editor unchanged.
    :param line: Original physical line.
    :returns: None.
    :raises AssertionError: Formatting accepted invalid or ambiguous text.
    """
    assert format_template(source) == dict(issue=issue, line=line)


def test_format_without_evaluation(monkeypatch):
    """Parse a disconnected helper without reading a missing data file.

    :param monkeypatch: Temporary stdio pipes for the same worker used in Management.
    :returns: None.
    :raises AssertionError: Formatting attempted to evaluate a file reference.
    """
    source = 'vendor:read_text_file("missing.csv")'
    raw = json.dumps(dict(format_only=True, source=source)).encode()
    stream = io.BytesIO()
    with monkeypatch.context() as patch:
        patch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(raw)))
        patch.setattr(sys, "stdout", SimpleNamespace(buffer=stream))
        serve_preview()
    assert json.loads(stream.getvalue())["source"] == 'vendor: read_text_file("missing.csv")'


def test_protect_incomplete_market_file(monkeypatch):
    """Preserve file notes and reject a layout which would change a published price feed.

    :param monkeypatch: Simulate a formatting defect before the native semantic check.
    :returns: None.
    :raises AssertionError: An altered binding could reach the editor.
    """
    header = "\ufeff# London feed to be completed\n"
    assert format_template(header) == dict(source=header)
    monkeypatch.setattr(template_formatting, "arrange_declarations", lambda *_: 'feed: "fallback"')
    assert format_template('feed: "primary"') == dict(issue="unsafe", line=1)
