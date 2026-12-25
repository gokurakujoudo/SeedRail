"""Exercise task IDs and execution numbers reused on independent desks."""

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from urllib.parse import urlencode

import httpx
import pytest
from management_examples import open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_contracts.rpc_messages import SeedDocument
from seedrail_contracts.rpc_transport import send_message
from seedrail_contracts.task_definitions import TaskState
from seedrail_management.management_command import parse_grants
from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted


def test_protect_manual_order(tmp_path):
    """Keep a one-off inspection out of scheduled imports even in the same folder.

    :param tmp_path: Private journals for all three services.
    :returns: None.
    """

    async def reserve_order(wire, engine, host):
        """Exercise forecast, managed registration and standalone import.

        :param wire: In-process HTTP channels.
        :param engine: Pricing runtime.
        :param host: Market worker.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            order = dict(as_of_date="2026-02-06", argv=["check-close.exe"], initial_state="Paused")
            snapshot = (await desk.post("temporary-tasks/preview", json=order)).json()
            confirm = dict(request_id="check-close", preview_id=snapshot["preview_id"])
            placed = (await desk.post("temporary-tasks", json=confirm)).json()
            key = engine.executions[placed["execution_id"]].key
            batch = make_seed(wire.root)
            collision = SeedDocument(replace(batch, tasks=(replace(batch.tasks[0], key=key),)))
            peer = desk.service.seed_service.delivery.peer
            query = urlencode(dict(access=json.dumps(dict(task_view=[""], read_temporary=[]))))
            report = await send_message(
                wire.client, peer, "management/forecast?" + query, collision
            )
            assert report.json()["items"][0]["change"] == "blocked"
            for address, path in [
                (peer, "management/seeds/market"),
                (wire.operator, "seeds?submission_id=market"),
            ]:
                with pytest.raises(httpx.HTTPStatusError) as conflict:
                    await send_message(wire.client, address, path, collision)
                assert conflict.value.response.status_code == 403
            assert engine.tasks[key].state == TaskState.PAUSED and len(engine.versions[key]) == 1

    asyncio.run(run_scenario(tmp_path, reserve_order))


def test_protect_historical_status(tmp_path):
    """Reading an old price must not disclose the replacement desk's current state.

    :param tmp_path: Private journals for all three services.
    :returns: None.
    """

    async def change_desk(wire, engine, host):
        """Assign the current key to another folder after a manual retry.

        :param wire: In-process HTTP channels.
        :param engine: Pricing runtime.
        :param host: Market worker.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            access = parse_grants("trader", "task_execute@market")
            headers = {"Authorization": "Bearer " + desk.service.store.set_access(access)}
            old = replace(make_seed(wire.root), scope=("", "market"))
            engine.submit_batch("initial", old)
            engine.commit_inputs(datetime.now(UTC), ExecutionStarted(1), ExecutionFinished(1, 2))
            command = dict(
                request_id="rerun",
                expected_version=0,
                action="force_rerun",
                key=dict(task_instance_id="quotes", as_of_date="2026-02-06"),
            )
            assert (await desk.post("operations", json=command, headers=headers)).status_code == 200
            engine.commit_inputs(datetime.now(UTC), ExecutionStarted(2), ExecutionFinished(2, 0))
            alternate = replace(old.tasks[0], initial_state=TaskState.PAUSED)
            engine.submit_batch("fund", replace(old, scope=("", "fund"), tasks=(alternate,)))
            run = (await desk.get("executions/2", headers=headers)).json()
            assert run["state"] == "Success" and run.get("instance_state") is None
            receipt = (await desk.get("operations/rerun", headers=headers)).json()
            assert receipt["execution"]["state"] == "Success"
            assert receipt["execution"].get("instance_state") is None
            assert (await desk.get("executions/2")).json()["instance_state"] == "Paused"

    asyncio.run(run_scenario(tmp_path, change_desk))


def test_pin_authorized_journal(tmp_path):
    """Stop a log read if a replacement runtime reuses a previously authorized number.

    :param tmp_path: Private journals for all three services.
    :returns: None.
    """

    async def change_source(wire, engine, host):
        """Switch runtime identities after permission checks and before opening the stream.

        :param wire: In-process HTTP channels.
        :param engine: Pricing runtime.
        :param host: Market worker.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            engine.submit_batch("initial", make_seed(wire.root))
            wire.after = partial(setattr, engine, "source", "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
            response = await desk.get(
                "executions/1/logs?stream=stdout&source=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
            )
            assert response.status_code == 409 and response.json()["code"] == "runtime_changed"
            assert "data" not in response.json()

    asyncio.run(run_scenario(tmp_path, change_source))
