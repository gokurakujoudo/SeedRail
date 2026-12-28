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


def test_layout_pricing_helper():
    """Group the price command by arguments even if a previous layout split the wrong ones.

    :returns: None.
    :raises AssertionError: An argument or comment moves or a second pass changes the helper.
    """
    source = r"""demo: (name, book, day) -> ["C:/Desk Operations/seedrail/venv/Scripts/python.exe", "-c", \
    "import sys; print(*sys.argv[1:]); print('Sample record checked', file=sys.stderr)", name, \
    book, f"{day}"]  # Check the desk feed"""
    expected = r"""demo: (name, book, day) -> \
    [ \
        "C:/Desk Operations/seedrail/venv/Scripts/python.exe", \
        "-c", \
        "import sys; print(*sys.argv[1:]); print('Sample record checked', file=sys.stderr)", \
        name, \
        book, \
        f"{day}" \
    ]  # Check the desk feed"""
    assert format_template(source) == dict(source=expected)
    assert format_template(source.replace("\\\n    ", "")) == dict(source=expected)
    assert format_template(expected) == dict(source=expected)


def test_align_manual_arguments():
    """Keep the operator's short multiline command readable after a long argument is removed.

    :returns: None.
    :raises AssertionError: Command items and the closing bracket use the same indentation.
    """
    expected = r"""tasks.fx.argv: \
    [ \
        "quotes", \
        portfolio \
    ]"""
    assert format_template(expected.replace("    ", "")) == dict(source=expected)
    assert format_template(expected) == dict(source=expected)


def test_layout_nav_dependencies():
    """Keep related dependency keys and values together, with aligned container boundaries.

    :returns: None.
    :raises AssertionError: A child is split by width or a closing delimiter is misplaced.
    """
    expected = r"""tasks.universe.depends: \
    { \
        "rule": "ALL", \
        "children": \
            [ \
                { \
                    "task_instance_id": f"{task_group_id}.carry_nav", \
                    "as_of_date": as_of_date, \
                    "required": "SuccessGroup" \
                }, \
                { \
                    "rule": "ANY", \
                    "children": \
                        [ \
                            {"task_instance_id": "primary", "as_of_date": as_of_date}, \
                            {"task_instance_id": "reserve", "as_of_date": as_of_date} \
                        ] \
                } \
            ] \
    }"""
    source = " ".join(line.rstrip("\\").strip() for line in expected.splitlines())
    assert format_template(source) == dict(source=expected)
    assert format_template(expected) == dict(source=expected)


def test_layout_operating_windows():
    """Keep the alternative opening times intact on either side of a conditional.

    :returns: None.
    :raises AssertionError: A short nested call is broken across the condition.
    """
    source = (
        'tasks.prices.not_before: at_time(as_of_date, "09:10+08:00") '
        'if source == "exchange" else at_time(as_of_date, "09:12+08:00")'
    )
    expected = r"""tasks.prices.not_before: at_time(as_of_date, "09:10+08:00") \
    if source == "exchange" \
    else at_time(as_of_date, "09:12+08:00")"""
    assert format_template(source) == dict(source=expected)
    assert format_template(expected) == dict(source=expected)


def test_layout_market_literals():
    """Retain inline notes, long indivisible arguments and the final optional comma.

    :returns: None.
    :raises AssertionError: An inline note becomes detached or the literal is split.
    """
    directory = "London Stock Exchange/" * 5
    source = 'tasks.fx.argv: ["read", \\ # vendor file\n"' + directory + 'ticks.csv",]'
    expected = (
        'tasks.fx.argv: \\\n    [ \\\n        "read", \\  # vendor file\n'
        '        "' + directory + 'ticks.csv", \\\n    ]'
    )
    assert format_template(source) == dict(source=expected)
    assert format_template(expected) == dict(source=expected)
    cwd = 'tasks.fx.cwd: "' + directory + '"'
    assert format_template(cwd) == dict(source='tasks.fx.cwd: \\\n    "' + directory + '"')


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
