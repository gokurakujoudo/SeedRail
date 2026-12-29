"""Cover a live Seeder changing after preview and immediately before registration."""

import asyncio
from dataclasses import replace
from datetime import UTC, date, datetime
from unittest.mock import patch

import pytest
from config_examples import send_action
from management_examples import open_monitor
from rpc_scenarios import run_scenario
from seedrail_contracts.task_definitions import InstanceKey
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionFinished,
    TaskControl,
    WorkerSnapshot,
    WorkerUpdate,
)
from unit.seeding.test_seed_service import open_prices

FRIDAY = InstanceKey('pricing("UK").seeder', date(2026, 2, 6))


def test_recheck_corrected_rollover(tmp_path):
    """Reject an old overwrite after the same Friday result was withdrawn and restored.

    :param tmp_path: Independent databases for the rollover and the desk.
    :returns: None.
    :raises AssertionError: A stale approval replaces the newly confirmed outcome.
    """

    async def correct_rollover(wire, engine, host):
        """Record two operator confirmations for the same undelivered continuation.

        :param wire: Local service transport.
        :param engine: Pricing Scheduler.
        :param host: Connected Worker.
        :returns: None.
        :raises AssertionError: Reaffirming a result leaves the original approval valid.
        """
        async with open_monitor(wire) as desk:
            publish, first = await open_prices(desk)
            await send_action(desk, "config/publish", publish, desk.admin)
            paused = dict(first, parameters=dict(portfolio="UK", source="manual"))
            await send_action(desk, "seeders/run", paused, desk.admin)
            confirm = TaskControl(
                FRIDAY, ControlAction.MARK_AS_SUCCESS, reason="Monday was registered externally."
            )
            engine.commit_inputs(datetime.now(UTC), confirm)
            replacement = dict(first, request_id="replace")
            plan = await send_action(desk, "seeders/run", replacement, desk.admin)
            engine.commit_inputs(datetime.now(UTC), TaskControl(FRIDAY, ControlAction.ABOLISH))
            engine.commit_inputs(datetime.now(UTC), confirm)
            stale = dict(replacement, confirmation=plan["confirmation"])
            current = await send_action(desk, "seeders/run", stale, desk.admin)
            assert current["status"] == "confirm"
            assert current["confirmation"] != plan["confirmation"]
            assert len(engine.versions[FRIDAY]) == 1
            assert engine.tasks[FRIDAY].correction_count == 3

    asyncio.run(run_scenario(tmp_path, correct_rollover))


def test_confirm_current_rollover(tmp_path):
    """Keep an old confirmation from displacing a newer attempt of the same version.

    :param tmp_path: Independent desk, scheduler and market Worker.
    :returns: None.
    :raises AssertionError: A stale approval stops the replacement or its prices.
    """

    async def replace_rollover(wire, engine, host):
        """Replace a Friday rollover after the first attempt ends.

        :param wire: Local transport.
        :param engine: Pricing scheduler.
        :param host: Market Worker.
        :returns: None.
        :raises AssertionError: The old confirmation survives a new execution.
        """
        async with open_monitor(wire) as desk:
            publish, first = await open_prices(desk)
            await send_action(desk, "config/publish", publish, desk.admin)
            await send_action(desk, "seeders/run", first, desk.admin)
            change = dict(
                first, request_id="replace", parameters=dict(portfolio="UK", source="vendor")
            )
            preview = await send_action(desk, "seeders/run", change, desk.admin)

            def rerun_rollover():
                """Replace the exact attempt without changing priority.

                :returns: None.
                """
                engine.commit_inputs(
                    datetime.now(UTC),
                    ExecutionFinished(engine.tasks[FRIDAY].active_id, error="Feed unavailable."),
                    TaskControl(FRIDAY, ControlAction.FORCE_RERUN),
                )

            rerun_rollover()
            stale = dict(change, confirmation=preview["confirmation"])
            refreshed = await send_action(desk, "seeders/run", stale, desk.admin)
            assert refreshed["status"] == "confirm" and not engine.switching
            assert refreshed["existing"]["active"] == engine.tasks[FRIDAY].active_id
            assert refreshed["confirmation"] != preview["confirmation"]
            wire.after = rerun_rollover
            approved = dict(change, confirmation=refreshed["confirmation"])
            result = await send_action(desk, "seeders/run", approved, desk.admin)
            assert result["status"] == "rejected" and not engine.switching
            assert len(engine.versions[FRIDAY]) == 1
            assert engine.tasks[FRIDAY].active_id == engine.tasks[FRIDAY].attempts[2]

            # Withdrawal clears the Worker without advancing the attempt or dispatch sequence.
            inspect = dict(change, request_id="recheck")
            earlier = await send_action(desk, "seeders/run", inspect, desk.admin)
            current = engine.executions[engine.tasks[FRIDAY].active_id]
            engine.commit_inputs(
                datetime.now(UTC),
                replace(engine.workers["market"], online=False),
                WorkerUpdate(current.execution_id, "market", current.dispatch_seq, None),
            )
            assert engine.executions[current.execution_id].worker is None
            stale = dict(inspect, confirmation=earlier["confirmation"])
            withdrawn = await send_action(desk, "seeders/run", stale, desk.admin)
            assert withdrawn["status"] == "confirm" and not withdrawn["existing"]["dispatched"]
            assert engine.tasks[FRIDAY].active_id == current.execution_id

    asyncio.run(run_scenario(tmp_path, replace_rollover))


def test_protect_deferred_rollover(tmp_path):
    """Never queue an overwrite behind a price feed that has yet to stop.

    :param tmp_path: Scheduler with a price feed and a parallel rollover.
    :returns: None.
    :raises AssertionError: A confirmed overwrite loses its reservation on the Seeder.
    """

    async def reprice_portfolio(wire, engine, host):
        """Change a sibling quote while the operator reviews a Friday replacement.

        :param wire: Private service transport.
        :param engine: Scheduler that owns both tasks.
        :param host: Isolated pricing Worker.
        :returns: None.
        :raises AssertionError: Confirmation silently queues a delayed cancellation.
        """
        async with open_monitor(wire) as desk:
            publish, first = await open_prices(desk)
            await send_action(desk, "config/publish", publish, desk.admin)
            await send_action(desk, "seeders/run", first, desk.admin)
            change = dict(
                first, request_id="rebalance", parameters=dict(portfolio="UK", source="vendor")
            )
            preview = await send_action(desk, "seeders/run", change, desk.admin)
            prices = InstanceKey('pricing("UK").prices', FRIDAY.as_of_date)
            engine.commit_inputs(
                datetime.now(UTC),
                WorkerSnapshot("backup", 1),
                TaskControl(prices, ControlAction.MARK_AS_READY),
            )
            engine.commit_inputs(
                datetime.now(UTC), replace(engine.tasks[prices].spec, priority=7200)
            )
            assert engine.switching == {prices}
            reply = await send_action(
                desk, "seeders/run", dict(change, confirmation=preview["confirmation"]), desk.admin
            )
            assert reply["status"] == "rejected" and not engine.has_pending_key(FRIDAY)

    asyncio.run(run_scenario(tmp_path, reprice_portfolio))


@pytest.mark.parametrize("retire", ["complete", "stopping", "switch"])
def test_freeze_monday_rollover(tmp_path, retire):
    """Revalidate the parent while the Scheduler holds the write decision.

    :param tmp_path: Isolated financial services.
    :param retire: Friday operation that races Monday admission.
    :returns: None.
    :raises AssertionError: A displaced Friday rollover creates a Monday task.
    """

    async def register_monday(wire, engine, host):
        """Interpose a Friday state change after the last Management read.

        :param wire: In-process service transport.
        :param engine: Current Scheduler.
        :param host: Connected pricing Worker.
        :returns: None.
        :raises AssertionError: Monday appears after the dispatch lost authority.
        """
        async with open_monitor(wire) as desk:
            publish, first = await open_prices(desk)
            await send_action(desk, "config/publish", publish, desk.admin)
            await send_action(desk, "seeders/run", first, desk.admin)
            task = engine.tasks[FRIDAY]
            delivery = desk.service.seed_service.delivery
            original = delivery.send_batch

            async def retire_parent(*args, **kwargs):
                """Finish, stop or replace the parent immediately before the final POST.

                :param args: Management submission and evaluated document.
                :param kwargs: Trusted registration constraints.
                :returns: The actual Scheduler decision.
                """
                event = {
                    "complete": ExecutionFinished(task.active_id, error="Worker lost."),
                    "stopping": TaskControl(FRIDAY, ControlAction.CANCEL),
                    "switch": replace(task.spec, priority=8200),
                }[retire]
                engine.commit_inputs(datetime.now(UTC), event)
                return await original(*args, **kwargs)

            grant = dict(task.spec.env)["SEEDRAIL_CONTINUATION"]
            with patch.object(delivery, "send_batch", retire_parent):
                result = await send_action(
                    desk,
                    "seeders/advance",
                    dict(day="2026-02-09", execution=task.active_id),
                    {"Authorization": "Bearer " + grant},
                )
            assert result["status"] == "rejected"
            assert {k.as_of_date for k in engine.tasks} == {FRIDAY.as_of_date}

    asyncio.run(run_scenario(tmp_path, register_monday))
