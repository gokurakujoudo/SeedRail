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
from seedrail_worker.rpc.delivery_store import inspect_order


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


async def exercise_expiry(clock, wire, runtime, host):
    """Expire a session between query, placement and response.

    :param clock: Shared Scheduler clock for registration and the first delivery attempt.
    :param wire: HTTP transport.
    :param runtime: Scheduler journal.
    :param host: Worker accepting the final order.
    :returns: None.
    """
    due = runtime.now + timedelta(minutes=5)
    runtime.commit_inputs(runtime.now, replace(make_seed(wire.root).tasks[0], not_before=due))
    assert not runtime.list_bindings("market")
    clock.now.return_value = due
    driver = wire.scheduler.driver
    expire = partial(driver.expire_sessions, 0)
    for step in ("lost", "query", "launch"):
        if step == "lost":
            wire.drop.add("/v1/executions/query")
        wire.after = partial(setattr, wire, "after", expire) if step == "launch" else expire
        await wire.scheduler.run_cycle()
        assert not driver.links and not runtime.executions[1].accepted_at
        assert runtime.executions[1].worker == "market"
        assert runtime.executions[1].dispatched_at == due
        assert runtime.executions[1].dispatch_seq == 1
        assert bool(host.query_execution(runtime.source, 1)) == (step == "launch")
        if step == "lost":
            # Real Worker receipts carry the host clock from here on.
            clock.now.side_effect = datetime.now
        wire.worker.lease = None
        await wire.worker.run_cycle()
        await wire.worker.run_cycle()
    assert runtime.executions[1].accepted_at and len(runtime.executions) == 1


def test_session_expiry(tmp_path):
    """Ignore a response for an expired session and reconcile the same ticket.

    :param tmp_path: Private service directory.
    :returns: None.
    """
    with (
        patch("seedrail_scheduler.rpc.dispatch_driver.datetime") as clock,
        patch("seedrail_scheduler.rpc.worker_sessions.datetime", clock),
    ):
        clock.now.return_value = datetime.now(UTC) - timedelta(minutes=5)
        asyncio.run(run_scenario(tmp_path, partial(exercise_expiry, clock)))


async def exercise_cutoff(wire, runtime, host):
    """Reconcile a missed launch after the pricing window closes.

    :param wire: HTTP transport.
    :param runtime: Scheduler journal.
    :param host: Worker with no durable booking.
    :returns: None.
    """
    deadline = runtime.now + timedelta(minutes=5)
    task = replace(make_seed(wire.root).tasks[0], deadline=deadline)
    runtime.commit_inputs(runtime.now, task)
    (booking,) = runtime.list_bindings("market")
    order = runtime.make_order(booking)
    assert booking.execution_id == 1 and not booking.accepted_at
    with (
        patch("seedrail_scheduler.rpc.dispatch_driver.datetime") as clock,
        patch("seedrail_scheduler.rpc.worker_sessions.datetime", clock),
    ):
        clock.now.return_value = deadline + timedelta(microseconds=1)
        await wire.scheduler.run_cycle()
    assert inspect_order(host.root, order).withdrawn
    assert not host.query_execution(runtime.source, 1)
    assert runtime.executions[1].outcome == "Overdue"
    assert runtime.tasks[task.key].state == "Overdue" and len(runtime.executions) == 1
    assert not runtime.list_bindings("market")


def test_missed_window(tmp_path):
    """Prevent a late Wrapper launch when a dispatch is outstanding.

    :param tmp_path: Private service directory.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_cutoff))
