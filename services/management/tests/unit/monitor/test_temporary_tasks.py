"""Protect temporary desk commands from other operators."""

import asyncio
import json

from rpc_scenarios import run_scenario


async def exercise_ownership(wire, engine, host):
    """Exercise the same owner rule for all task actions.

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
        for op in (
            "pause",
            "resume",
            "mark_as_ready",
            "force_rerun",
            "skip",
            "cancel",
            "abolish",
            "mark_as_success",
            "interrupt",
        ):
            command = dict(key=data["key"], action=op, expected_version=0, request_id=op)
            if op in ("mark_as_success", "abolish", "interrupt"):
                command.update(
                    expected_state="Paused",
                    expected_execution_id=1,
                    expected_correction=0,
                    reason="Reconciled bank report.",
                )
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
        with pytest.raises(ProtocolError, match="scope_changed"):
            await desk.service.call_scheduler("commands", other)
        assert engine.executions[1].state == "Paused"
        assert not desk.service.db.execute("SELECT id FROM requests WHERE actor='bob'").fetchall()
        assert (
            await desk.get(
                "audit?principal=bob&task_instance_id=" + data["key"]["task_instance_id"]
            )
        ).json()["items"][0]["result"] == "permission_denied"
        assert (await desk.post(path, headers=desk.other, json=req)).status_code == 403
        command = dict(key=data["key"], expected_version=0, request_id="skip", action="skip")
        assert (await desk.post("/operations", json=command)).json()["state"] == "Skipped"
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


def test_share_london_commands(tmp_path):
    """Keep registered temporary commands in their original trading desk.

    :param tmp_path: Isolated service root.
    :returns: None.
    """
    from config_examples import make_change, send_action
    from management_examples import open_monitor
    from seedrail_management.management_command import parse_grants

    async def share_command(wire, engine, host):
        """Rename a desk between preview and confirmation and verify inherited access.

        :param wire: Private service network.
        :param engine: Local runtime.
        :param host: Market worker.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            a, b = [
                (
                    await send_action(
                        desk, "config/create_folder", make_change(name=n, parent_id=""), desk.admin
                    )
                )["folder_id"]
                for n in ("UK", "US")
            ]
            folder = await send_action(
                desk, "config/create_folder", make_change(name="London", parent_id=a), desk.admin
            )
            child = folder["folder_id"]
            body = dict(
                folder_id=child,
                as_of_date="2026-02-09",
                argv=["load", "private"],
                initial_state="Paused",
            )
            preview = (await desk.post("temporary-tasks/preview", json=body)).json()["preview_id"]
            request = dict(preview_id=preview, request_id="confirm")
            await send_action(
                desk, "config/rename_folder", make_change(**folder, name="London FX"), desk.admin
            )
            result = await send_action(desk, "temporary-tasks", request)
            assert engine.tasks
            header = {
                "Authorization": "Bearer "
                + desk.service.store.set_access(parse_grants("relief", "one_off_task_execute@" + a))
            }
            assert (
                (await desk.get("one-off-folders", headers=header))
                .json()[child]
                .endswith("London FX")
            )
            assert not (await desk.get("instances", headers=desk.other)).json()["total"]
            assert "private" not in (await desk.get("executions/1", headers=header)).text
            assert await send_action(desk, "temporary-tasks", request) == result
            assert (
                await desk.post(
                    "temporary-tasks/preview", json=dict(body, folder_id=b), headers=header
                )
            ).status_code == 403
            assert (await desk.get("instances", headers=header)).json()["total"] == 1
            command = dict(
                request_id="close", action="cancel", expected_version=0, key=result["key"]
            )
            assert (await desk.post("operations", json=command, headers=header)).json()[
                "state"
            ] == "Cancelled"
            desk.service.sessions.replace_grants(parse_grants("relief", "task_view"))
            assert not (await desk.get("operations", headers=header)).json()["items"]
            assert (await desk.get("operations/close", headers=header)).status_code == 403
            # Alice now works on the new desk only. A claimed preview belongs to the old desk.
            snapshot = "temporary-tasks/previews/" + preview
            desk.service.sessions.replace_grants(parse_grants("alice", "one_off_task_execute@" + b))
            assert (await desk.get(snapshot)).status_code == 403
            desk.service.sessions.replace_grants(parse_grants("alice", "one_off_task_execute@" + a))
            assert (await desk.get(snapshot)).json()["request_id"] == "confirm"

    asyncio.run(run_scenario(tmp_path, share_command))
