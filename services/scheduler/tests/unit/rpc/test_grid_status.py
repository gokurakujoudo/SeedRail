"""Check the visible lifetime of a quote as it retries, pauses and changes desks."""

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from rpc_examples import make_seed
from seedrail_contracts.task_definitions import TaskState
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionAccepted,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
    WorkerSnapshot,
)
from seedrail_scheduler.rpc.grid_queries import GridQueries
from seedrail_scheduler.rpc.worker_sessions import WorkerSessions
from seedrail_scheduler.store.service_runtime import ServiceRuntime

OPEN = datetime(2026, 2, 6, 9, tzinfo=UTC)
MINUTE = timedelta(minutes=1)


def read_quote(engine, detail=("",)):
    """Read the same logical quote under different execution grants.

    :param engine: The local pricing journal.
    :param detail: Folders where the reader can inspect execution records.
    :returns: The quote cell for the only business day in this scenario.
    """
    view = GridQueries(WorkerSessions(engine), ["exchange"])
    grants = json.dumps(dict(task_view=[""], read_formal=detail))
    result = asyncio.run(view.read_grid(grants, anchor="quotes"))
    return result["items"][0]


def test_trace_retry_time(tmp_path):
    """Keep the last state change through delayed reports, manual holds and recovery.

    :param tmp_path: Private pricing database and command directory.
    :returns: None.
    """
    database = tmp_path / "market.sqlite"
    seed = make_seed(tmp_path)
    quote = replace(seed.tasks[0], retries=1, retry_delay=5 * MINUTE)
    with ServiceRuntime(database) as engine:
        engine.commit_inputs(OPEN, WorkerSnapshot("exchange", 1), replace(seed, tasks=(quote,)))
        engine.commit_inputs(OPEN + MINUTE, ExecutionAccepted(1))
        ready = read_quote(engine)
        assert ready["state_changed_at"] == OPEN and ready["state"] == "Ready"
        assert ready["total_attempts"] == 1 and not ready["limited"]
        engine.commit_inputs(OPEN + 3 * MINUTE, ExecutionStarted(1, OPEN + 2 * MINUTE))
        assert read_quote(engine)["state_changed_at"] == OPEN + 3 * MINUTE
        engine.commit_inputs(OPEN + 4 * MINUTE, ExecutionFinished(1, 2))
        waiting = read_quote(engine)
        assert waiting["state"] == "WaitTime" and waiting["total_attempts"] == 2
        assert waiting["state_changed_at"] == OPEN + 4 * MINUTE
        assert waiting["retry_at"] == OPEN + 9 * MINUTE
        engine.commit_inputs(OPEN + 5 * MINUTE, TaskControl(quote.key, ControlAction.PAUSE))
        engine.advance_clock(OPEN + 7 * MINUTE)

    with ServiceRuntime(database) as engine:
        paused = read_quote(engine)
        assert paused["state"] == "Paused" and paused["retry_at"] == waiting["retry_at"]
        assert paused["state_changed_at"] == OPEN + 5 * MINUTE
        limited = read_quote(engine, ())
        assert limited["limited"] and limited["state_changed_at"] == paused["state_changed_at"]
        assert limited["total_attempts"] is limited["attempts"] is limited["retry_at"] is None
        engine.commit_inputs(OPEN + 8 * MINUTE, TaskControl(quote.key, ControlAction.RESUME))
        engine.advance_clock(OPEN + 10 * MINUTE)
        released = read_quote(engine)
        assert released["state_changed_at"] == OPEN + 9 * MINUTE
        assert released["retry_at"] is None and released["total_attempts"] == 2
        engine.commit_inputs(OPEN + 11 * MINUTE, WorkerSnapshot("exchange", 1))
        engine.commit_inputs(OPEN + 12 * MINUTE, ExecutionStarted(2), ExecutionFinished(2, 0))
        engine.commit_inputs(OPEN + 13 * MINUTE, TaskControl(quote.key, ControlAction.ABOLISH))
        engine.commit_inputs(OPEN + 14 * MINUTE, ExecutionFinished(2, 0))
        withdrawn = read_quote(engine)
        assert withdrawn["state"] == "Abolished" and withdrawn["total_attempts"] == 2
        assert withdrawn["state_changed_at"] == OPEN + 13 * MINUTE


def test_count_quote_versions(tmp_path):
    """Count every allocated attempt only when all contributing versions are visible.

    :param tmp_path: Isolated database for the exchange and valuation desks.
    :returns: None.
    """
    seed = make_seed(tmp_path)
    quote = replace(seed.tasks[0], initial_state=TaskState.PAUSED)
    with ServiceRuntime(tmp_path / "desks.sqlite") as engine:
        engine.commit_inputs(OPEN, replace(seed, tasks=(quote,), scope=("", "exchange")))
        assert read_quote(engine)["state_changed_at"] == OPEN
        engine.commit_inputs(
            OPEN + MINUTE,
            replace(
                seed,
                tasks=(replace(quote, priority=5),),
                task_group_template_id="valuation",
                task_group_id="valuation.A",
                scope=("", "valuation"),
            ),
        )
        revised = read_quote(engine)
        assert revised["state"] == "Paused" and revised["state_changed_at"] == OPEN + MINUTE
        assert revised["version"] == 1 and revised["attempts"] == 1
        assert revised["total_attempts"] == 2
        valuation = read_quote(engine, ("valuation",))
        assert not valuation["limited"] and valuation["attempts"] == 1
        assert valuation["total_attempts"] is None
