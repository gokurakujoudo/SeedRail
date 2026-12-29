"""Compare confirmed quote registrations with their later operational history."""

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from rpc_examples import make_seed
from seedrail_contracts.historical_seeds import HistoricalWindow
from seedrail_contracts.task_definitions import InstanceKey
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionSuperseded,
    TaskControl,
    WorkerSnapshot,
)
from seedrail_scheduler.rpc.grid_queries import GridQueries
from seedrail_scheduler.rpc.worker_sessions import WorkerSessions
from seedrail_scheduler.store.service_runtime import ServiceRuntime

OPEN = datetime(2026, 2, 6, 9, tzinfo=UTC)
MINUTE = timedelta(minutes=1)


def read_market(engine, detail=("",), **options):
    """Read the market grid with independently scoped execution grants.

    :param engine: Journal for this business calendar.
    :param detail: Permitted historical folders.
    :param options: Range and cell budget.
    :returns: One Scheduler observation.
    :raises AssertionError: The private registration list is absent.
    """
    view = GridQueries(WorkerSessions(engine), ["exchange"])
    grants = json.dumps(dict(task_view=[""], read_formal=detail))
    result = asyncio.run(view.read_grid(grants, group="prices.A", **options))
    assert "_registrations" in result
    return result


def test_replay_market_replacements(tmp_path):
    """Activate Friday and Monday together after the old feed stops.

    :param tmp_path: Temporary SQLite and business file directory.
    :returns: None.
    :raises AssertionError: A pending or manual change is misattributed.
    """
    file = tmp_path / "prices.sqlite"
    quotes = make_seed(tmp_path)
    friday = replace(quotes, submission_id="desk.friday")
    monday = replace(make_seed(tmp_path, 9), submission_id="desk.monday")
    with ServiceRuntime(file) as engine:
        engine.commit_inputs(OPEN, WorkerSnapshot("exchange", 1))
        engine.submit_batch("before", quotes, OPEN)
        engine.commit_inputs(OPEN + MINUTE, HistoricalWindow((friday, monday)))
        waiting = read_market(engine)["_registrations"]
        assert set(waiting["waiting"]) == {"desk.friday", "desk.monday"}
        assert [r["submission"] for r in waiting["changes"]] == ["before"]
        assert not read_market(engine, start=monday.as_of_date, detail=())["_registrations"]
        assert read_market(engine, start=monday.as_of_date)["_registrations"]["waiting"] == {
            "desk.monday": "2026-02-09"
        }
    with ServiceRuntime(file) as engine:
        assert len(read_market(engine)["_registrations"]["waiting"]) == 2
        engine.commit_inputs(OPEN + 2 * MINUTE, ExecutionSuperseded(1))
        result = read_market(engine)
        history = result["_registrations"]
        assert not history["waiting"] and not history["incomplete"]
        assert sorted((r["submission"], r["version"]) for r in history["changes"]) == [
            ("before", 0),
            ("desk.friday", 1),
            ("desk.monday", 0),
        ]
        limited = read_market(engine, limit=1)
        assert limited["registered_total"] == 2 and len(limited["items"]) == 1
        assert len(limited["_registrations"]["changes"]) == 1
        assert not read_market(engine, detail=())["_registrations"]
        assert limited["next_page"] == dict(day=monday.as_of_date, task="valuation")
        page = read_market(engine, before=monday.as_of_date, before_id="valuation", limit=1)
        assert page["registered_counts"] == limited["registered_counts"]
        assert len(page["items"]) == 1 and page["next_page"] is None
        assert page["items"] != limited["items"]
        engine.executions[1] = replace(engine.executions[1], queued_at=None)
        missing = read_market(engine)["_registrations"]
        assert next(r["activated"] for r in missing["changes"] if r["submission"] == "before") == ""


def test_protect_market_versions(tmp_path):
    """Distinguish a manual priority and a missing receipt from an import.

    :param tmp_path: Temporary command and pricing database.
    :returns: None.
    :raises AssertionError: A hidden or unverified registration was disclosed.
    """
    seed = make_seed(tmp_path)
    closed = replace(seed, tasks=(replace(seed.tasks[0], skip_when=True),))
    with ServiceRuntime(tmp_path / "revisions.sqlite") as engine:
        engine.submit_batch("initial", replace(closed, scope=("", "eu")), OPEN)
        replacement = replace(closed, submission_id="desk.revised", scope=("", "us"))
        engine.commit_inputs(OPEN + MINUTE, HistoricalWindow((replacement,)))
        engine.commit_inputs(
            OPEN + 2 * MINUTE,
            TaskControl(seed.tasks[0].key, ControlAction.FORCE_RERUN, priority=4000),
        )
        view = read_market(engine)
        assert view["items"][0]["version"] == 2
        assert [r["version"] for r in view["_registrations"]["changes"]] == [0, 1]
        restricted = read_market(engine, detail=("us",))["_registrations"]["changes"]
        assert len(restricted) == 1 and restricted[0]["restricted"] is True
        assert not read_market(engine, detail=("eu",))["_registrations"]["changes"]
        engine.operations.db.execute("DELETE FROM seed_results WHERE id='initial'")
        missing = read_market(engine)["_registrations"]
        assert missing["incomplete"] and len(missing["changes"]) == 1
        engine.commit_inputs(OPEN + 3 * MINUTE, make_seed(tmp_path, 9))
        assert read_market(engine, start=make_seed(tmp_path, 9).as_of_date)["_registrations"][
            "incomplete"
        ]


def test_project_market_handoff(tmp_path):
    """Use the canonical group suffix when locating Friday's waiting Seeder.

    :param tmp_path: Private registration and trading calendars.
    :returns: None.
    :raises AssertionError: A historical prefix masks a real handoff.
    """
    seed = make_seed(tmp_path)
    monday = make_seed(tmp_path, 9).as_of_date
    key = InstanceKey("prices.A.seeder", seed.as_of_date)
    seeder = replace(seed.tasks[0], key=key, task_id="seeder", not_before=OPEN + MINUTE)
    seed = replace(seed, tasks=(seeder,), business_offsets=((str(monday), 1, False),))
    with ServiceRuntime(tmp_path / "handoffs.sqlite") as engine:
        engine.submit_batch("handoff", seed, OPEN)
        assert read_market(engine, end=monday)["handoffs"][0]["seeder"] == key
