"""Check the access boundary of a transfer between two regional quote desks."""

import json
import sqlite3
from contextlib import closing

import pytest
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_management.seeding.history_selection import prepare_selection
from seedrail_management.seeding.seed_registry import collect_series


def test_hide_previous_desk():
    """Show a cross-desk action only while the reader can still see the original quote.

    :returns: None.
    :raises AssertionError: A regional operator learns the other desk's execution details.
    """
    info = dict(
        template="pricing",
        group="pricing()",
        runtime_source="live",
        include=False,
        parameters={},
        day="2026-12-01",
        scope=["", "us"],
        seeder={},
    )
    quote = dict(
        day=info["day"],
        task="london",
        key="2026-12-01/london",
        decision="choose",
        reason="Previous desk",
        worker="london-feed",
        version=3,
        latest_execution_id=43,
        execution_number=2,
        state="Success",
        outcome="Success",
        origin_scope=["", "uk"],
        invalid_window=False,
        after=dict(task_id="price"),
    )
    records = {"desk": dict(info=info)}
    with pytest.raises(ProtocolError, match="invalid_selection"):
        prepare_selection(records, [quote], (quote["key"],) * 2)
    prepare_selection(records, [quote], (quote["key"],))
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE seed_runs(id,series,info,status)")
        db.execute(
            "INSERT INTO seed_runs VALUES('desk','uk-us',?,'registered')", (json.dumps(info),)
        )
        rows = collect_series(db, [], {"us", "uk"}, runtime_source="live")
        action = rows[0]["history"][0]["actions"][0]
        assert action["choice"] == "replaced" and action["target"] == 4
        assert action["worker"] == "london-feed"
        restricted = collect_series(db, [], {"us"}, runtime_source="live")
        assert restricted[0]["history"][0]["actions"] == []
        assert "london-feed" not in str(restricted)
        for source, day in (("live", "2026-12-07"), ("retired", "2026-12-08")):
            data = dict(info, day=day, runtime_source=source, include=True)
            db.execute(
                "INSERT INTO seed_runs VALUES(?,'uk-us',?,'waiting')", (source, json.dumps(data))
            )
        active = dict(submission="desk.live", current=True, active=100, state="Running")
        group = collect_series(db, [active], runtime_source="live")[0]
        assert group["status"] == "active" and group["link"]["day"] == "2026-12-07"
        assert len(group["history"]) == 3 and group["history"][0]["instance"] is None
