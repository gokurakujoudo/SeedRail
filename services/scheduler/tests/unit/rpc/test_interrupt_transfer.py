"""Interrupt a real Python import through the public Management desk."""

import asyncio
import socket
from contextlib import ExitStack
from dataclasses import replace

from management_examples import open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_contracts.task_definitions import TaskDependency
from worker_examples import open_feed, quote_program, wait_for_wrapper


async def exercise_interruption(wire, engine, host):
    """Hold downstream valuation while an interrupted price provider is reconciled.

    :param wire: Local services connected through their actual ASGI handlers.
    :param engine: Durable Scheduler writer.
    :param host: Worker managing an independent Python command.
    :returns: None.
    :raises AssertionError: A command restarts or a stale observation changes its outcome.
    :raises OSError: The test feed cannot be opened.
    """
    with ExitStack() as feed:
        await interrupt_feed(wire, engine, host, feed)


async def interrupt_feed(wire, engine, host, feed):
    """Interrupt a live feed without sleeping through a business deadline.

    :param wire: Test network.
    :param engine: Durable Scheduler.
    :param host: Worker with the original execution.
    :param feed: Keep the socket open until termination has been verified.
    :returns: None.
    """
    listener = feed.enter_context(socket.socket())
    friday = make_seed(wire.root, code=quote_program(listener))
    friday = replace(friday, tasks=(replace(friday.tasks[0], retries=2),))
    monday = make_seed(wire.root, 9)
    key = friday.tasks[0].key
    next_key = monday.tasks[0].key
    target = dict(task_instance_id="quotes", as_of_date="2026-02-06")
    async with open_monitor(wire) as desk:
        engine.submit_batch("friday", friday)
        engine.submit_batch(
            "monday",
            replace(
                monday,
                tasks=(replace(monday.tasks[0], depends=TaskDependency(key, "SuccessGroup")),),
            ),
        )
        await wire.scheduler.run_cycle()
        feed.enter_context(open_feed(listener))
        await wire.worker.run_cycle()
        assert engine.tasks[key].state == "Running"
        request = dict(
            key=target,
            expected_version=0,
            action="interrupt",
            expected_execution_id=1,
            request_id="stop-feed",
        )
        response = await desk.post("operations", json=request)
        assert response.raise_for_status().json()["status"] == "stopping"
        assert engine.tasks[key].state == "Running" and engine.list_bindings("market")
        assert (await desk.get("instances/detail", params=target)).json()["actions"] == []
        await wire.scheduler.run_cycle()
        wait_for_wrapper(host, engine.source, 1)
        await wire.worker.run_cycle()
        assert not engine.tasks[key].active_id
        assert host.query_execution(engine.source, 1).reason == "interrupt"
        assert engine.executions[1].outcome == engine.tasks[key].state == "Interrupted"
        assert not engine.list_bindings("market") and engine.tasks[key].attempts == [1]
        assert not engine.tasks[next_key].decision.settled
        assert engine.tasks[next_key].state == "WaitDependency"
        detail = (await desk.get("instances/detail", params=target)).json()
        assert detail["release_candidates"] == [
            dict(task_instance_id="valuation", as_of_date="2026-02-09")
        ]
        correction = dict(
            request,
            request_id="external",
            action="mark_as_success",
            expected_state="Interrupted",
            expected_correction=0,
        )
        assert (await desk.post("operations", json=correction)).status_code == 422
        correction["reason"] = "Reconciled against the signed end-of-day quote file."
        for _ in range(2):
            decision = (await desk.post("operations", json=correction)).raise_for_status().json()
            assert decision["state"] == "ManuallySucceeded" and decision["execution_id"] == 1
        result = (await desk.get("executions/1")).json()
        assert result["state"] == "ManuallySucceeded" and result["outcome"] == "Interrupted"
        assert result["corrections"][0]["principal"] == "alice" and len(result["corrections"]) == 1
        assert engine.tasks[next_key].state == "Ready" and len(engine.executions) == 2


def test_interrupt_transfer(tmp_path):
    """Wait for an actual Worker stop before allowing external reconciliation.

    :param tmp_path: Private business, journal and Worker files.
    :returns: None.
    :raises AssertionError: The public command bypasses a Worker or the current attempt.
    """
    asyncio.run(run_scenario(tmp_path, exercise_interruption))
