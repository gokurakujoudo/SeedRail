"""Replay broken connections at both edges of the Scheduler transaction."""

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from management_examples import open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_contracts.management_messages import OperatorCommand
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_management.management_command import parse_grants
from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted


def test_audit_corrected_stop(tmp_path):
    """Keep a natural pricing failure when the desk corrects it before the first stop poll.

    :param tmp_path: Isolated Worker, Scheduler and desk journals.
    :returns: None.
    :raises AssertionError: A later correction obscures the original result in the stop audit.
    """

    async def reconcile_quotes(wire, engine, host):
        """Post a signed price file while another operator waits for a stop receipt.

        :param wire: Isolated service transport.
        :param engine: Scheduler handling the quote import.
        :param host: Local Worker assigned to the import.
        :returns: None.
        :raises AssertionError: Polling loses the process result or duplicates its record.
        """
        async with open_monitor(wire) as desk:
            engine.submit_batch("quotes", make_seed(wire.root))
            engine.commit_inputs(datetime.now(UTC), ExecutionStarted(1))
            key = dict(task_instance_id="quotes", as_of_date="2026-02-06")
            stop = dict(request_id="stop", key=key, expected_version=0, action="interrupt")
            stop["expected_execution_id"] = 1
            assert (await desk.post("operations", json=stop)).json()["status"] == "stopping"
            engine.commit_inputs(datetime.now(UTC), ExecutionFinished(1, 7))
            confirm = dict(
                stop,
                request_id="confirm",
                action="mark_as_success",
                expected_state="Failure",
                expected_correction=0,
                reason="Signed prices matched the exchange.",
            )
            result = await desk.post("operations", json=confirm, headers=desk.other)
            assert result.raise_for_status().json()["state"] == "ManuallySucceeded"
            await desk.service.run_cycle()
            (await desk.get("operations/stop")).raise_for_status()
            rows = (await desk.get("audit?request_id=stop")).json()["items"]
            (entry,) = [json.loads(r["context"]) for r in rows if r["result"] == "stop_resolved"]
            assert entry["state"] == "ManuallySucceeded"
            assert entry["outcome"] == "Failure" and entry["exit_code"] == 7

    asyncio.run(run_scenario(tmp_path, reconcile_quotes))


async def exercise_recovery(wire, engine, host):
    """Recover the original request without executing a delayed release.

    :param wire: RPC fault injector.
    :param engine: Runtime journal.
    :param host: Exchange Worker.
    :raises ProtocolError: Injected at the transport boundary and handled by the monitor.
    :returns: None.
    """
    async with open_monitor(wire) as desk:
        service = desk.service
        key = dict(task_instance_id="quotes", as_of_date="2026-02-06")
        req = dict(request_id="cancel", key=key, expected_version=0, action="cancel")
        engine.submit_batch("prices", make_seed(wire.root))
        wire.drop.add("/v1/management/commands")
        result = await desk.post("operations", json=req)
        assert result.json()["status"] == "pending_lookup"
        assert engine.executions[1].stop_reason == "cancel"
        events = (await desk.get("audit?request_id=cancel")).json()["items"]
        assert events[0]["result"] == "pending_lookup"
        await wire.scheduler.run_cycle()
        wire.drop.add("/v1/management/receipts/cancel")
        await service.run_cycle()
        await service.run_cycle()
        assert not service.db.execute("SELECT receipt FROM requests").fetchone()[0]
        service.next_check = 0
        await service.run_cycle()
        assert service.db.execute("SELECT receipt FROM requests").fetchone()[0]
        settled = (await desk.get("operations/cancel")).json()
        assert (
            len(
                [
                    e
                    for e in (await desk.get("audit?request_id=cancel")).json()["items"]
                    if e["result"] == "stop_resolved" and "Cancelled" in e["context"]
                ]
            )
            == 1
        )
        assert (await desk.get("operations")).json()["items"][0]["status"] == "stop_resolved"
        assert settled["status"] == "stopping" and settled["execution"]["state"] == "Cancelled"
        assert (await desk.get("operations/cancel", headers=desk.other)).status_code == 404
        assert (await desk.post("operations", json=req | dict(action="skip"))).status_code == 409
        rerun = req | dict(request_id="retry", action="force_rerun")
        original = service.call_scheduler

        async def drop_write(path, command=None):
            """Lose only a mutation before the Scheduler receives it.

            :param path: Target method.
            :param command: Original operation.
            :returns: Upstream response.
            :raises ProtocolError: Connection failed before delivery.
            """
            if command:
                raise ProtocolError("scheduler_unreachable", 503)
            return await original(path)

        with patch.object(service, "call_scheduler", side_effect=drop_write):
            assert (await desk.post("operations", json=rerun)).json()["status"] == "pending_lookup"
        service.next_check = 0
        await service.run_cycle()
        pending = (await desk.get("operations/retry")).json()
        assert pending["status"] == "confirmation_required" and pending["can_reconfirm"]
        service.sessions.replace_grants(parse_grants("alice", "audit,task_execute@elsewhere"))
        restricted = (await desk.get("operations/retry")).json()
        assert restricted["status"] == "confirmation_required" and not restricted["can_reconfirm"]
        assert (await desk.post("operations/retry/reconfirm", json={})).status_code == 403
        service.sessions.replace_grants(
            parse_grants("alice", "audit,task_execute,one_off_task_execute")
        )
        assert (await desk.post("operations", json=rerun)).json()[
            "status"
        ] == "confirmation_required"
        assert len(engine.executions) == 1
        confirmed = await desk.post("operations", json=rerun | dict(reconfirm=True))
        assert confirmed.json()["execution_id"] == 2
        assert len(engine.executions) == 2
        old = engine.source
        try:
            wire.after = lambda: setattr(engine, "source", "new-source")
            changed = await desk.post("operations", json=req | dict(request_id="source-race"))
            assert (
                changed.json()["code"] == "runtime_changed" and not engine.executions[2].stop_reason
            )
            assert (await desk.post("operations", json=rerun)).json()["code"] == "runtime_changed"
            assert (await desk.get("operations/retry")).status_code == 409
        finally:
            engine.source = old
        assert (await desk.get("operations/source-race")).json()["reason"] == "runtime_changed"
        rows = (await desk.get("audit?request_id=retry&execution_id=2")).json()["items"]
        assert len(rows) == 1 and rows[0]["operation"] == "force_rerun"
        assert rows[0]["execution_number"] == 2
        assert (await desk.get("audit?execution_number=2")).json()["items"] == rows
        command = json.loads(
            service.db.execute("SELECT command FROM requests WHERE id='retry'").fetchone()[0]
        )
        service.db.execute("UPDATE requests SET receipt=NULL WHERE id='retry'")
        service.db.commit()
        result = await desk.post("operations", json=rerun | dict(reconfirm=True))
        assert result.json()["execution_id"] == 2 and len(engine.executions) == 2
        with pytest.raises(ValueError, match="one control"):
            OperatorCommand.model_validate(command | {"control": None})


def test_offline_recovery(tmp_path):
    """Only a deliberate confirmation may deliver a missing request.

    :param tmp_path: Private journals.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_recovery))


async def exercise_admission(wire, engine, host):
    """Keep formal Seed files and temporary identities disjoint.

    :param wire: RPC applications.
    :param engine: Scheduler.
    :param host: Local Worker.
    :returns: None.
    """
    async with open_monitor(wire) as desk:
        body = dict(
            argv=["price.exe"],
            as_of_date="2026-02-06",
            expected_exit_codes=[3, 0, 3],
            initial_state="Paused",
            env={"PRIVATE": "secret-value"},
        )
        preview = (await desk.post("temporary-tasks/preview", json=body)).json()
        assert preview["definition"]["expected_exit_codes"] == [0, 3]
        assert "secret-value" not in str(preview)
        payload = dict(preview_id=preview["preview_id"], request_id="unique")
        result = (await desk.post("temporary-tasks", json=payload)).json()
        assert result["state"] == "Paused"
        assert (await desk.get("instances", headers=desk.other)).json()["items"] == []
        detail = (await desk.get("instances/detail", params=result["key"])).json()
        assert "mark_as_ready" in detail["actions"] and "resume" in detail["actions"]
        assert (
            "secret-value" not in str(detail)
            and "secret-value" not in (await desk.get("audit")).text
        )
        spec = next(iter(engine.tasks.values())).spec
        formal = make_seed(wire.root)
        existing = replace(
            formal.tasks[0],
            key=replace(spec.key, task_instance_id="temporary.scheduled"),
            initial_state=spec.initial_state,
        )
        assert (
            engine.submit_batch("existing-formal", replace(formal, tasks=(existing,)))[0]["status"]
            == "added"
        )
        with pytest.raises(ProtocolError, match="reserved"):
            engine.submit_batch("formal", replace(make_seed(wire.root), tasks=(spec,)))
        payload = dict(
            json.loads(desk.service.db.execute("SELECT command FROM requests").fetchone()[0])
        )
        with pytest.raises(ProtocolError, match="identity_conflict"):
            await desk.service.call_scheduler(
                "commands",
                OperatorCommand.model_validate_json(
                    json.dumps(payload | {"request_id": "another"})
                ),
            )
        engine_before = engine.read_revision()
        invalid = payload | dict(
            identity="loop",
            request_id="cycle",
            temporary=payload["temporary"]
            | dict(depends={"task_instance_id": "temporary.loop", "as_of_date": "2026-02-06"}),
        )
        bad = await desk.service.call_scheduler(
            "commands", OperatorCommand.model_validate_json(json.dumps(invalid))
        )
        assert bad["status"] == "rejected" and not bad["execution_id"]
        wire.scheduler.driver.update_capacity("market", False)
        assert (await desk.get("workers")).json()["items"][0]["reason"] == "reconciling"
        (host.root / "admission.flag").write_bytes(b"0")
        await wire.worker.run_cycle()
        blocked = (await desk.get("workers")).json()["items"][0]
        assert blocked["reason"] == "storage_blocked" and blocked["blocked_reason"]
        wire.scheduler.driver.expire_sessions(0)
        offline = (await desk.get("workers")).json()["items"][0]
        assert offline["reason"] == "offline" and not offline["connected"]
        assert offline["heartbeat"] == blocked["heartbeat"] and offline["available"] == 0
        assert engine.read_revision() > engine_before


def test_command_isolation(tmp_path):
    """Prevent a temporary request from replacing a production task.

    :param tmp_path: Isolated service directory.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_admission))
