"""Protect bookings when a session or local database fails during delivery."""

import asyncio
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from unittest.mock import patch

import httpx
import pytest
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_contracts.rpc_transport import send_message
from seedrail_scheduler.domain.worker_events import ExecutionAccepted


async def exercise_missing(wire, runtime, host):
    """Prevent a missing booking record from authorizing another launch.

    :param wire: HTTP transport.
    :param runtime: Scheduler journal.
    :param host: Worker missing an accepted booking.
    :returns: None.
    """
    with patch.object(
        runtime, "read_receipts", side_effect=sqlite3.OperationalError("private database path")
    ):
        with pytest.raises(httpx.HTTPStatusError) as error:
            await send_message(wire.client, wire.operator, "seeds/booking")
        assert error.value.response.status_code == 503
        assert "private database" not in error.value.response.text
    runtime.submit_batch("booking", make_seed(wire.root))
    runtime.commit_inputs(datetime.now(UTC), ExecutionAccepted(1))
    await wire.scheduler.run_cycle()
    assert not runtime.workers["market"].online
    wire.worker.due = 0
    await wire.worker.run_cycle()
    assert not runtime.workers["market"].online
    assert runtime.list_bindings("market")[0].accepted_at and not host.pool.live


def test_missing_booking(tmp_path):
    """Keep a reservation isolated across heartbeats.

    :param tmp_path: Private service directory.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_missing))


async def exercise_expiry(wire, runtime, host):
    """Expire a session between query, placement and response.

    :param wire: HTTP transport.
    :param runtime: Scheduler journal.
    :param host: Worker accepting the final order.
    :returns: None.
    """
    now = datetime.now(UTC)
    runtime.commit_inputs(
        now, replace(make_seed(wire.root).tasks[0], not_before=now + timedelta(milliseconds=10))
    )
    await asyncio.sleep(0.02)
    driver = wire.scheduler.driver
    expire = partial(driver.expire_sessions, 0)
    for step in ("lost", "query", "launch"):
        if step == "lost":
            wire.drop.add("/v1/executions/query")
        wire.after = partial(setattr, wire, "after", expire) if step == "launch" else expire
        await wire.scheduler.run_cycle()
        assert not driver.links and not runtime.executions[1].accepted_at
        assert runtime.executions[1].worker == "market"
        assert bool(host.query_execution(runtime.source, 1)) == (step == "launch")
        wire.worker.lease = None
        await wire.worker.run_cycle()
        await wire.worker.run_cycle()
    assert runtime.executions[1].accepted_at and len(runtime.executions) == 1


def test_session_expiry(tmp_path):
    """Ignore a response for an expired session and reconcile the same ticket.

    :param tmp_path: Private service directory.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_expiry))


async def exercise_cutoff(wire, runtime, host):
    """Reconcile a missed launch after the pricing window closes.

    :param wire: HTTP transport.
    :param runtime: Scheduler journal.
    :param host: Worker with no durable booking.
    :returns: None.
    """
    now = datetime.now(UTC)
    task = replace(make_seed(wire.root).tasks[0], deadline=now + timedelta(milliseconds=10))
    runtime.commit_inputs(now, task)
    await asyncio.sleep(0.02)
    await wire.scheduler.run_cycle()
    assert not host.query_execution(runtime.source, 1)
    assert runtime.executions[1].outcome == "Overdue"
    assert not runtime.list_bindings("market")


def test_missed_window(tmp_path):
    """Prevent a late Wrapper launch when a dispatch is outstanding.

    :param tmp_path: Private service directory.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_cutoff))
