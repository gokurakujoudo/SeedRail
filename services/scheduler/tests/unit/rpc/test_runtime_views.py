"""Inspect the effective state and original result independently when a quote is withdrawn."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime

from management_examples import open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from scenarios.cash_scenario import BALANCE, CASH_WORKER, CUTOFF
from seedrail_contracts.cascade_requests import CascadeBatch, RecoveryItem
from seedrail_contracts.task_definitions import InstanceKey, TaskDependency, TaskSpec, TaskState
from seedrail_scheduler.domain.execution_records import (
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
    WorkerUpdate,
)
from seedrail_scheduler.rpc.runtime_views import RuntimeViews
from seedrail_scheduler.rpc.worker_sessions import WorkerSessions
from seedrail_scheduler.store.service_runtime import ServiceRuntime


def test_report_transfer_stop(tmp_path):
    """Distinguish a real stop from other settlement tasks held in the same repair.

    :param tmp_path: Private journal for the settlement desk.
    :returns: None.
    :raises AssertionError: The desk reports a pending stop for work that never ran.
    """
    transfer = InstanceKey("transfer", BALANCE.as_of_date)
    notice = InstanceKey("transfer_notice", BALANCE.as_of_date)
    with ServiceRuntime(tmp_path / "transfers.sqlite") as engine:
        view = RuntimeViews(WorkerSessions(engine), [CASH_WORKER.name])
        engine.commit_inputs(
            CUTOFF,
            replace(CASH_WORKER, managed=True),
            TaskSpec(BALANCE, initial_state=TaskState.PAUSED),
            TaskSpec(transfer, TaskDependency(BALANCE)),
            TaskSpec(notice, TaskDependency(transfer)),
        )
        engine.commit_inputs(
            CUTOFF, TaskControl(BALANCE, "mark_as_success", reason="Reconciled with the bank.")
        )
        engine.commit_inputs(CUTOFF, ExecutionStarted(2))
        selection = (
            RecoveryItem(1, TaskState.MANUALLY_SUCCEEDED, False, None),
            RecoveryItem(2, TaskState.RUNNING, False, None),
            RecoveryItem(3, TaskState.WAIT_DEPENDENCY, False, None),
        )
        engine.commit_inputs(CUTOFF, CascadeBatch("cash.desk", "repair", "signed", selection))
        assert engine.current_frame.stop_requests == [2]
        assert [view.read_execution(i)["stop_pending"] for i in (1, 2, 3)] == [False, True, False]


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
        engine.commit_inputs(
            datetime.now(UTC), ExecutionStarted(1), ExecutionFinished(1, exit_code=0)
        )
        item = (await desk.get("instances")).json()["items"][0]
        assert "abolish" in item["actions"] and item["state"] == "Success"
        req = dict(key=key, action="abolish", expected_version=0, request_id="withdraw")
        assert (await desk.post("operations", json=req)).status_code == 422
        assert (
            await desk.post("operations", json=req | {"action": "interrupt"})
        ).status_code == 422
        withdrawn = (
            await desk.post(
                "operations",
                json=req
                | dict(expected_state="Success", expected_execution_id=1, expected_correction=0),
            )
        ).json()
        assert withdrawn["state"] == "Abolished" and withdrawn["execution_id"] == 1
        assert (await desk.get("instances")).json()["items"][0]["actions"] == [
            "force_rerun",
            "mark_as_success",
        ]
        run = await desk.post(
            "operations", json=req | dict(action="force_rerun", request_id="rerun")
        )
        assert run.json()["execution_id"] == 2
        engine.commit_inputs(
            datetime.now(UTC), ExecutionStarted(2), ExecutionFinished(2, exit_code=2)
        )
        result = (await desk.get("executions/2")).json()
        assert result["state"] == "Failure" and result["instance_state"] == "Failure"
        wire.scheduler.driver.expire_sessions(0)
        engine.submit_batch("again", replace(batch, tasks=(replace(batch.tasks[0], priority=5),)))
        assert (await desk.get("instances")).json()["items"][0]["workers"][0]["reason"] == "offline"


def test_result_views(tmp_path):
    """Show the latest execution after an earlier withdrawal.

    :param tmp_path: Private journals.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_actions))


def test_preview_price_withdrawal(tmp_path):
    """Show only outstanding alerts that a price withdrawal would release.

    :param tmp_path: Private price and Worker journals.
    :returns: None.
    :raises AssertionError: An unrelated branch appears or a true alert disappears.
    """

    async def inspect_alerts(wire, engine, host):
        """Distinguish a failure policy from the exact exit-code mismatch condition.

        :param wire: Local services with authenticated requests.
        :param engine: Friday price publisher.
        :param host: Worker assigned to the quote command.
        :returns: None.
        :raises AssertionError: Proposed releases disagree with the actual correction.
        """
        async with open_monitor(wire) as desk:
            friday = make_seed(wire.root)
            engine.submit_batch("prices", friday)
            key = friday.tasks[0].key
            for day, condition in ((9, "FailureGroup"), (10, "Failure"), (11, "SuccessGroup")):
                batch = make_seed(wire.root, day)
                task = replace(batch.tasks[0], depends=TaskDependency(key, condition))
                engine.submit_batch(f"valuations-{day}", replace(batch, tasks=(task,)))
            engine.commit_inputs(datetime.now(UTC), ExecutionStarted(1), ExecutionFinished(1, 0))
            query = dict(task_instance_id="quotes", as_of_date="2026-02-06")
            view = (await desk.get("instances/detail", params=query)).raise_for_status().json()
            assert view["release_candidates"] == [
                dict(task_instance_id="valuation", as_of_date="2026-02-09")
            ]
            command = dict(
                action="abolish",
                key=query,
                expected_version=0,
                expected_execution_id=1,
                expected_state="Success",
                expected_correction=0,
                request_id="bad-prices",
            )
            result = await desk.post("operations", json=command)
            assert result.raise_for_status().json()["state"] == "Abolished"
            assert engine.executions[1].outcome == "Success" and engine.executions[1].exit_code == 0
            assert engine.executions[2].state == "Ready"
            assert engine.executions[3].state == "WaitDependency"
            assert engine.executions[4].inputs[0].state == "Success"

    asyncio.run(run_scenario(tmp_path, inspect_alerts))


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
            assert quote["actions"] == ["cancel", "mark_as_success"]
            cancel = dict(command, action="cancel", request_id="stop-feed")
            result = (await desk.post("operations", json=cancel)).raise_for_status().json()
            assert result["status"] == "accepted" and result["execution_id"] == 1
            assert engine.executions[1].state == "Cancelled" and not engine.list_bindings("market")

    asyncio.run(run_scenario(tmp_path, inspect_withdrawal))
