"""Inspect active and best results independently when a quote is withdrawn."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime

from management_examples import open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_scheduler.domain.execution_records import ExecutionFinished, WorkerUpdate


async def exercise_actions(wire, engine, host):
    """Withdraw a price, re-run it and distinguish the resulting failure.

    :param wire: Local HTTP applications.
    :param engine: Business journal.
    :param host: Quote Worker.
    :returns: None.
    """
    async with open_monitor(wire) as desk:
        batch = make_seed(wire.root)
        engine.submit_batch("quotes", batch)
        key = dict(task_instance_id="quotes", as_of_date="2026-02-06")
        from seedrail_scheduler.domain.execution_records import ExecutionStarted

        engine.commit_inputs(
            datetime.now(UTC), ExecutionStarted(1), ExecutionFinished(1, exit_code=0)
        )
        item = (await desk.get("instances")).json()["items"][0]
        assert "abolish" in item["actions"] and item["state"] == "Success"
        req = dict(key=key, action="abolish", expected_version=0, request_id="withdraw")
        withdrawn = (await desk.post("operations", json=req)).json()
        assert withdrawn["state"] == "Abolished" and withdrawn["execution_id"] is None
        assert (await desk.get("instances")).json()["items"][0]["actions"] == ["force_rerun"]
        run = await desk.post(
            "operations", json=req | dict(action="force_rerun", request_id="rerun")
        )
        assert run.json()["execution_id"] == 2
        engine.commit_inputs(
            datetime.now(UTC), ExecutionStarted(2), ExecutionFinished(2, exit_code=2)
        )
        result = (await desk.get("executions/2")).json()
        assert result["state"] == "Failure" and result["instance_state"] == "Abolished"
        wire.scheduler.driver.expire_sessions(0)
        engine.submit_batch("again", replace(batch, tasks=(replace(batch.tasks[0], priority=5),)))
        assert (await desk.get("instances")).json()["items"][0]["workers"][0]["reason"] == "offline"


def test_result_views(tmp_path):
    """Separate execution failure from a higher-ranked withdrawal.

    :param tmp_path: Private journals.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_actions))


def test_protect_pending_reassignment(tmp_path):
    """Keep a dispatched price import cancellable while it waits for another host.

    :param tmp_path: Isolated Scheduler journal and market Worker storage.
    :returns: None.
    :raises AssertionError: Skip bypasses a prior dispatch or Cancel loses the attempt.
    """

    async def inspect_withdrawal(wire, engine, host):
        """Withdraw before acceptance and compare the available actions with RPC outcomes.

        :param wire: Local service transport.
        :param engine: Market scheduler with one reserved execution.
        :param host: Temporary market Worker.
        :returns: None.
        :raises AssertionError: The dashboard or engine treats the import as never dispatched.
        """
        async with open_monitor(wire) as desk:
            engine.submit_batch("prices", make_seed(wire.root))
            engine.commit_inputs(
                datetime.now(UTC),
                replace(engine.workers["market"], online=False),
                WorkerUpdate(1, "market", 1, None),
            )
            quote = (await desk.get("instances")).raise_for_status().json()["items"][0]
            assert quote["reason"] == "waiting_for_worker" and quote["active_id"] == 1
            command = dict(key=quote["key"], expected_version=0)
            for action in ("skip", "mark_as_ready", "force_rerun"):
                reply = await desk.post(
                    "operations", json=dict(command, action=action, request_id=action)
                )
                assert reply.raise_for_status().json()["status"] == "rejected"
                assert engine.tasks[engine.executions[1].key].active_id == 1
            assert quote["actions"] == ["cancel"]
            cancel = dict(command, action="cancel", request_id="stop-feed")
            result = (await desk.post("operations", json=cancel)).raise_for_status().json()
            assert result["status"] == "accepted" and result["execution_id"] == 1
            assert engine.executions[1].state == "Cancelled" and not engine.list_bindings("market")

    asyncio.run(run_scenario(tmp_path, inspect_withdrawal))
