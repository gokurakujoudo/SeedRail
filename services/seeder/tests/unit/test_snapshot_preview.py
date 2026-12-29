"""Exercise isolated portfolio simulations with no repository-wide dependencies."""

import asyncio
import io
import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from scenarios.template_scenario import PRICING, ROLLOVER, VALUATION
from seedrail_seeder.snapshot_preview import serve_preview, simulate_group


@pytest.mark.parametrize("mode", ["single", "history", "forecast"])
def test_reuse_market_snapshot(monkeypatch, mode):
    """Keep date expressions fresh while reading the selected file only once.

    :param monkeypatch: Count actual template loads and declaration reads.
    :param mode: One requested day, historical selection or forecast.
    :returns: None.
    """
    from seedrail_seeder import snapshot_preview, template_inputs

    loaders = []
    for name in ("load_config", "read_group"):
        reader = AsyncMock(wraps=getattr(snapshot_preview, name))
        for module in (snapshot_preview, template_inputs):
            monkeypatch.setattr(module, name, reader)
        loaders.append(reader)
    options = {} if mode == "single" else {mode + "_end": "2026-02-09"}
    report = asyncio.run(
        simulate_group(
            "pricing",
            PRICING,
            "2026-02-06",
            {"portfolio": "UK"},
            expressions={"source": 'f"close-{as_of_date}"'},
            **options,
        )
    )
    if mode == "forecast":
        assert [row["day"] for row in report["days"]] == ["2026-02-06", "2026-02-09"]
    else:
        days = report.get("days", [report])
        expected = ["2026-02-06", "2026-02-09"] if mode == "history" else ["2026-02-06"]
        assert [row["preview"]["tasks"][0]["argv"][1] for row in days] == [
            "close-" + day for day in expected
        ]
    assert [reader.await_count for reader in loaders] == [1, 1]


def test_project_midweek_chain(monkeypatch):
    """Project only group business days and stop before an incomplete date.

    :param monkeypatch: Isolated cell limit for a two-date trading simulation.
    :returns: None.
    """
    monkeypatch.setattr("seedrail_seeder.snapshot_preview.MAX_FORECAST_TASKS", 4)
    template = PRICING.replace("ALL_WEEKDAYS", "WEDNESDAYS")
    result = asyncio.run(
        simulate_group(
            "pricing", template, "2026-12-02", {"portfolio": "EU"}, forecast_end="2026-12-20"
        )
    )
    assert result["truncated"]
    assert [d["day"] for d in result["days"]] == ["2026-12-02", "2026-12-09"]
    assert all(d["paused"] and not d["skipped"] for d in result["days"])
    assert "argv" not in str(result)
    one = asyncio.run(
        simulate_group(
            "pricing", template, "2026-12-02", {"portfolio": "EU"}, forecast_end="2026-12-04"
        )
    )
    assert one == dict(days=result["days"][:1], truncated=False)


@pytest.mark.parametrize(
    "expression,rollover",
    [
        ("calendars.ALL_WEEKDAYS", "20260209"),
        ("calendars.ALL_DAYS", "20260207"),
        ("calendars.WEDNESDAYS", "20260211"),
        ("calendars.END_OF_MONTHS", "20260228"),
        ("calendars.ALL_WEEKDAYS.minus(calendars.MONDAYS)", "20260210"),
    ],
)
def test_choose_settlement_day(expression, rollover):
    """Compute the next settlement day with the calendar entered in the editor.

    :param expression: Native LCL singleton or calendar composition.
    :param rollover: Next valid date after Friday, February 6.
    :returns: None.
    :raises AssertionError: The selected calendar leaks into the independent price import.
    """
    source = ROLLOVER.replace(
        "seeder.business_calendar: calendars.ALL_WEEKDAYS",
        f"settlement: {expression}\nseeder.business_calendar: settlement",
    )
    report = asyncio.run(simulate_group("pricing", source, "2026-02-06", {"portfolio": "EU"}))
    prices, seeder = report["preview"]["tasks"]
    assert rollover in seeder["argv"]
    assert "business_calendar" not in prices


@pytest.mark.parametrize("invalid", ['"weekday"', '"weekdays"', '"all_days"', '["MONDAYS"]'])
def test_reject_calendar_aliases(invalid):
    """Reject pseudo-calendar names before building the price import.

    :param invalid: A quoted alias or collection in place of a calendar.
    :returns: None.
    :raises AssertionError: The editor would accept an unsupported expression.
    """
    text = PRICING.replace("calendars.ALL_WEEKDAYS", invalid)
    with pytest.raises(ValueError, match="seeder.business_calendar.*calendars.ALL_WEEKDAYS"):
        asyncio.run(simulate_group("pricing", text, "2026-02-06", {"portfolio": "EU"}))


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
    assert report["preview"]["group"] == 'pricing("HK")'
    tasks = report["preview"]["tasks"]
    assert "20260209" in tasks[1]["argv"] and "<snapshot>" not in str(tasks)
    assert "seedrail-snapshot-" not in str(report)
    assert tasks[0]["expected_exit_codes"] is None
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
    repeated = PRICING + "market: 1\nmarket: 2\n"
    with pytest.raises(ValueError, match="market.*once"):
        asyncio.run(simulate_group("pricing", repeated))
    paused = asyncio.run(simulate_group("pricing", repeated + "enabled: False\n"))
    assert paused == {"enabled": False, "parameters": {}}
    assert asyncio.run(simulate_group("", PRICING, header_only=True)) == {
        "template": "pricing",
        "enabled": True,
        "parameters": {},
    }
    with pytest.raises(ValueError, match="task_group_template_id"):
        asyncio.run(simulate_group("", PRICING))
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


@pytest.mark.parametrize(
    ("source", "error"),
    [
        (
            (ROLLOVER + 'tasks.prices.argv: ["price"]\n'),
            "duplicate_instance_key",
        ),
        (
            PRICING + "tasks.prices.depends: tasks.prices\n",
            "dependency_cycle",
        ),
        (PRICING.replace("pricing", "wrong"), "invalid"),
    ],
)
def test_classify_graph_errors(monkeypatch, source, error):
    """Distinguish proven graph defects from ordinary client input failures.

    :param monkeypatch: Private simulation channel.
    :param source: Pricing feed with a broken declaration.
    :param error: Expected safe diagnostic.
    :returns: None.
    """
    stream = io.BytesIO()
    body = json.dumps(
        dict(template="pricing", source=source, day="2026-02-06", parameters=dict(portfolio="HK"))
    ).encode()
    with monkeypatch.context() as patch:
        patch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(body)))
        patch.setattr(sys, "stdout", SimpleNamespace(buffer=stream))
        if error == "invalid":
            with pytest.raises(ValueError):
                serve_preview()
        else:
            serve_preview()
            assert json.loads(stream.getvalue()) == dict(error=error)
