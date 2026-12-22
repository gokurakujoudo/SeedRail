"""Protect temporary desk commands from other operators."""

import asyncio
import json

from rpc_scenarios import run_scenario


async def exercise_ownership(wire, engine, host):
    """Exercise the same owner rule for all seven actions.

    :param wire: Local RPC hosts.
    :param engine: Pricing runtime.
    :param host: Pricing worker.
    :returns: None.
    """
    from management_examples import open_monitor

    async with open_monitor(wire) as desk:
        body = dict(
            as_of_date="2026-02-06", argv=["check.exe", "portfolio-A"], initial_state="Paused"
        )
        path = "/temporary-tasks"
        preview = await desk.post(path + "/preview", json=body)
        assert not engine.tasks and preview.json()["definition"]["expected_exit_codes"] is None
        req = dict(preview_id=preview.json()["preview_id"], request_id="submit")
        response = await desk.post(path, json=req)
        data = response.json()
        assert data["status"] == "accepted" and data["execution_id"] == 1
        assert (await desk.post(path, json=req)).json()["execution_id"] == 1
        assert len(engine.tasks) == len(engine.executions) == 1
        for op in ("pause", "resume", "mark_as_ready", "force_rerun", "skip", "cancel", "abolish"):
            command = dict(key=data["key"], action=op, expected_version=0, request_id=op)
            assert (
                await desk.post("/operations", headers=desk.other, json=command)
            ).status_code == 403
        import pytest
        from seedrail_contracts.management_messages import OperatorCommand
        from seedrail_contracts.rpc_transport import ProtocolError

        other = OperatorCommand.model_validate_json(
            json.dumps(
                dict(
                    principal="bob",
                    request_id="bypass",
                    source=engine.source,
                    control=dict(key=data["key"], action="resume", expected_version=0),
                )
            )
        )
        with pytest.raises(ProtocolError, match="temporary_owner_required"):
            await desk.service.call_scheduler("commands", other)
        assert engine.executions[1].state == "Paused"
        assert not desk.service.db.execute("SELECT id FROM requests WHERE actor='bob'").fetchall()
        assert (
            await desk.get(
                "audit?principal=bob&task_instance_id=" + data["key"]["task_instance_id"]
            )
        ).json()["items"][0]["result"] == "temporary_owner_required"
        assert (await desk.post(path, headers=desk.other, json=req)).status_code == 403
        assert (await desk.post("/operations", json=command | {"action": "skip"})).json()[
            "state"
        ] == "Skipped"
        rerun = command | {"request_id": "reopen", "action": "force_rerun"}
        assert (await desk.post("/operations", headers=desk.admin, json=rerun)).json()[
            "execution_id"
        ] == 2


def test_temporary_owner(tmp_path):
    """Prevent unauthorized launch, cancellation and withdrawal.

    :param tmp_path: Private runtime.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_ownership))
