"""Check how forecasts extend a registered graph across business dates."""

import asyncio
import json
from dataclasses import replace
from datetime import UTC, date, datetime

from rpc_examples import make_seed
from seedrail_contracts.grid_projections import ForecastInputs, GridProjection
from seedrail_contracts.task_definitions import InstanceKey, TaskState
from seedrail_scheduler.rpc.grid_queries import GridQueries
from seedrail_scheduler.rpc.worker_sessions import WorkerSessions
from seedrail_scheduler.store.service_runtime import ServiceRuntime


def test_grid_projected_seeder(tmp_path):
    """Keep Friday's actual quote when Tuesday's forecast reaches a new Seeder.

    :param tmp_path: Private pricing and registration journal.
    :returns: None.
    """
    opened = datetime(2026, 2, 6, 9, tzinfo=UTC)
    grants = json.dumps(dict(task_view=[""], read_formal=[""]))
    friday = make_seed(tmp_path)
    monday = make_seed(tmp_path, 9)
    next_day = InstanceKey("valuation", date(2026, 2, 10))
    origin = InstanceKey("prices.A.seeder", friday.as_of_date)
    seeder = replace(friday.tasks[0], key=origin, task_id="seeder", initial_state=TaskState.PAUSED)
    with ServiceRuntime(tmp_path / "market.sqlite") as engine:
        engine.submit_batch("desk.close", replace(friday, tasks=(*friday.tasks, seeder)), opened)
        engine.submit_batch("nav", monday, opened)
        view = GridQueries(WorkerSessions(engine), ["exchange"])
        held = asyncio.run(view.read_grid(grants, anchor=origin.task_instance_id, part="current"))
        assert held["items"][0]["state"] == "Paused"
        assert not held["_origins"]["attempts"]
        projection = GridProjection(
            source=engine.source,
            revision=engine.read_revision(),
            candidates=[ForecastInputs(key=next_day, parents=[origin])],
        )
        query = dict(anchor="valuation", projection=projection)
        extra = asyncio.run(view.read_grid(grants, **query, part="plan"))
        assert extra["_predictions"][0]["parents"] == [origin]
        assert {i["key"] for i in extra["items"]} == {
            origin,
            friday.tasks[0].key,
            monday.tasks[0].key,
        }
        # A projected root cannot take the slot already occupied by Friday.
        limited = asyncio.run(view.read_grid(grants, **query, limit=2))
        assert limited["truncated"] and not limited["_predictions"]
        assert [t["key"] for t in limited["items"]] == [friday.tasks[0].key, monday.tasks[0].key]
        empty = asyncio.run(view.read_grid(grants, anchor="unknown", projection=projection))
        assert not empty["items"] and not empty["_predictions"]


def test_grid_projected_edges(tmp_path):
    """Return the new candidate edge without rereading unrelated registered tasks.

    :param tmp_path: Isolated quote portfolio.
    :returns: None.
    """
    opened = datetime(2026, 2, 6, 9, tzinfo=UTC)
    grants = json.dumps(dict(task_view=[""], read_formal=[""]))
    monday = make_seed(tmp_path, 9)
    tuesday = make_seed(tmp_path, 10)
    missing = InstanceKey("quotes", date(2026, 2, 6))
    with ServiceRuntime(tmp_path / "quotes.sqlite") as engine:
        engine.submit_batch("nav", monday, opened)
        independent = replace(tuesday.tasks[0], depends=None)
        engine.submit_batch("manual", replace(tuesday, tasks=(independent,)), opened)
        view = GridQueries(WorkerSessions(engine), ["exchange"])
        projection = GridProjection(
            source=engine.source,
            revision=engine.read_revision(),
            candidates=[ForecastInputs(key=missing, parents=[])],
        )
        query = dict(anchor="valuation")
        before = asyncio.run(view.read_grid(grants, **query, part="current"))
        assert len(before["items"]) == 2
        assert before["items"][0]["restricted"] and not before["items"][0]["parents"]
        after = asyncio.run(view.read_grid(grants, **query, projection=projection, part="plan"))
        assert len(after["items"]) == 1 and after["items"][0]["key"] == monday.tasks[0].key
        assert after["_predictions"][0]["key"] == missing
        assert after["items"][0]["candidate_parents"] == [missing]
        assert not after["items"][0]["restricted"] and not after["items"][0]["evidence_parents"]
