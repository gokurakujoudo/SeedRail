"""Reproduce late actions against a settled price and a replacement version."""

import asyncio
from dataclasses import replace

import httpx
import pytest
from rpc_examples import make_seed
from rpc_scenarios import run_scenario


async def exercise_replays(wire, engine, host):
    """Repeat a forced publication after the new attempt has also closed.

    :param wire: Authenticated HTTP transport.
    :param engine: Journal for today's portfolio.
    :param host: Original Worker.
    :returns: None.
    """
    settings = wire.scheduler.config
    peer = wire.operator
    url = f"http://127.0.0.1:{peer.port}/v1/management/commands"
    headers = {"Authorization": "Bearer " + settings.management_token}
    batch = make_seed(wire.root)
    engine.submit_batch("prices", batch)
    key = {"task_instance_id": "quotes", "as_of_date": "2026-02-06"}

    def build_request(action, request_id):
        """Construct an action against the observed quote version.

        :param action: Desk action.
        :param request_id: Client retry key.
        :returns: Transport envelope.
        """
        return dict(
            principal="desk",
            request_id=request_id,
            source=engine.source,
            control=dict(key=key, expected_version=0, action=action),
        )

    first = build_request("force_rerun", "early")
    assert (
        await wire.client.post(url, json=first, headers={"Authorization": "Bearer " + peer.token})
    ).status_code == 401
    denied = await wire.client.post(url, json=first, headers=headers)
    assert denied.json()["status"] == "rejected"
    stop = build_request("cancel", "c1")
    assert (await wire.client.post(url, json=stop, headers=headers)).json()["status"] == "stopping"
    await wire.scheduler.run_cycle()
    assert engine.executions[1].outcome == "Cancelled"
    assert (await wire.client.post(url, json=first, headers=headers)).json() == denied.json()
    run = build_request("force_rerun", "rerun")
    wire.drop.add("/v1/management/commands")
    with pytest.raises(httpx.ReadTimeout):
        await wire.client.post(url, json=run, headers=headers)
    assert len(engine.executions) == 2
    await wire.client.post(url, json=build_request("cancel", "c2"), headers=headers)
    await wire.scheduler.run_cycle()
    assert engine.executions[2].outcome == "Cancelled"
    replay = await wire.client.post(url, json=run, headers=headers)
    assert replay.json()["execution_id"] == 2 and len(engine.executions) == 2
    assert (
        await wire.client.post(url, json=build_request("cancel", "rerun"), headers=headers)
    ).status_code == 409
    engine.submit_batch("v1", replace(batch, tasks=(replace(batch.tasks[0], priority=9),)))
    stale = await wire.client.post(url, json=build_request("cancel", "c3"), headers=headers)
    assert stale.json()["status"] == "rejected" and "version" in stale.json()["reason"]
    assert not engine.executions[3].stop_reason
    assert (
        await wire.client.post(url, json=run | {"source": "foreign"}, headers=headers)
    ).status_code == 409


def test_operator_replays(tmp_path):
    """Protect the latest version and never apply a prior request twice.

    :param tmp_path: Private journals.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_replays))
