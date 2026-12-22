"""Verify monitor reads and denials against the same Scheduler as the Worker."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from management_examples import issue_header, open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_contracts.rpc_messages import SchedulerSettings
from seedrail_scheduler.domain.execution_records import ExecutionAccepted


async def exercise_queries(wire, engine, host):
    """Separate a missing price dependency from time, admission and capacity waits.

    :param wire: Real service handlers.
    :param engine: Restorable Scheduler.
    :param host: Connected exchange Worker.
    :returns: None.
    """
    async with open_monitor(wire) as desk:
        assert (await desk.get("workers")).json()["items"][0]["reason"] == "available"
        monday = make_seed(wire.root, 9)
        engine.submit_batch("monday", monday)
        key = dict(task_instance_id="valuation", as_of_date="2026-02-09")
        revision = engine.read_revision()
        record = (await desk.get("instances/detail", params=key)).json()
        assert record["state"] == "WaitDependency" and "not been registered" in record["reason"]
        assert record["decision"]["verdict"] == "WAITING"
        assert "pause" in record["actions"] and "argv" not in str(record)
        assert (
            await desk.get("instances/detail", params=key | {"task_instance_id": "missing"})
        ).status_code == 404
        assert (await desk.get("executions/999")).status_code == 404
        assert (await desk.get("executions/1/logs?stream=stdout")).json()[
            "code"
        ] == "not_dispatched"
        result = (
            await desk.get(
                "instances",
                params={"state": "WaitDependency", "as_of_date": "2026-02-09", "group": "prices.A"},
                headers=desk.viewer,
            )
        ).json()
        assert result["total"] == 1 and not result["items"][0]["actions"]
        assert not (await desk.get("instances?group=unknown")).json()["items"]
        assert revision == engine.read_revision() == result["revision"]
        friday = make_seed(wire.root)
        task = friday.tasks[0]
        later = datetime.now(UTC) + timedelta(days=1)
        engine.submit_batch("early", replace(friday, tasks=(replace(task, not_before=later),)))
        assert (await desk.get("instances")).json()["items"][0]["reason"] == "not_before"
        engine.submit_batch("labels", replace(friday, tasks=(replace(task, tags={"report"}),)))
        details = (await desk.get("instances")).json()["items"][0]
        assert details["workers"][0]["reason"] == "tag_mismatch"
        engine.submit_batch("market", friday)
        assert (await desk.get("workers")).json()["items"][0]["reason"] == "full"
        details = (await desk.get("instances")).json()["items"][0]
        assert details["reason"] == "dispatched"
        eid = details["active_id"]
        assert (await desk.get(f"executions/{eid}/logs?stream=stdout")).json()[
            "code"
        ] == "awaiting_worker_record"
        wire.drop.add(f"/v1/executions/{eid}/logs")
        assert (await desk.get(f"executions/{eid}/logs?stream=stderr")).json()[
            "code"
        ] == "log_unavailable"
        engine.commit_inputs(datetime.now(UTC), ExecutionAccepted(eid))
        assert (await desk.get("instances")).json()["items"][0]["reason"] == "accepted"
        history = (
            await desk.get(
                "executions", params=dict(task_instance_id="quotes", as_of_date="2026-02-06")
            )
        ).json()["items"]
        assert len(history) == 3 and history[-1]["assignments"] == [
            dict(dispatch_seq=1, worker="market")
        ]
        assert (await desk.get(f"executions/{eid}")).json()["state"] == "Ready"
        engine.submit_batch("replace", replace(friday, tasks=(replace(task, priority=6),)))
        assert not (await desk.get("instances")).json()["items"][0]["actions"]
        wire.scheduler.driver.expire_sessions(0)
        assert (await desk.get("workers")).json()["items"][0]["reason"] == "offline"
        assert (await desk.get(f"executions/{eid}/logs?stream=stderr")).json()[
            "code"
        ] == "worker_offline"


def test_monitor_queries(tmp_path):
    """Correlate execution history with a changing quote definition.

    :param tmp_path: Private test directory.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_queries))


async def exercise_access(wire, engine, host):
    """Rotate and revoke a grant while keeping the service running.

    :param wire: Authenticated RPC hosts.
    :param engine: Scheduler writer.
    :param host: Worker.
    :returns: None.
    """
    async with open_monitor(wire) as desk:
        assert (await desk.get("audit", headers=desk.viewer)).status_code == 403
        assert (
            await desk.get("workers", headers={"Authorization": "Basic bad"})
        ).status_code == 401
        assert (await desk.get("operations/not-found")).status_code == 404
        for header in [desk.viewer, desk.admin]:
            assert (
                await desk.get("executions/1/logs?stream=stdout", headers=header)
            ).status_code == 403
        for params in ["stream=stdin", "stream=stderr&limit=0", "stream=stderr&offset=-1"]:
            assert (await desk.get("executions/1/logs?" + params)).status_code == 422
        path = "temporary-tasks/preview"
        for body in (
            {"admin": True},
            {"principal": "alice"},
            {"business_calendar": " "},
            {"argv": ["cmd.bat"]},
        ):
            assert (
                await desk.post(path, json=dict(argv=["x"], as_of_date="2026-02-06") | body)
            ).status_code == 422
        assert (await desk.post(path, headers=desk.viewer, json={})).status_code == 403
        old = desk.viewer
        fresh = issue_header(desk.service.store, "reader", ["view"])
        assert (await desk.get("workers", headers=old)).status_code == 401
        assert (await desk.get("workers", headers=fresh)).status_code == 200
        issue_header(desk.service.store, "reader", [])
        assert (await desk.get("workers", headers=fresh)).status_code == 401
        log = await desk.get("audit?principal=reader")
        assert all(event["principal"] == "reader" for event in log.json()["items"])
        assert "permission_denied" in log.text and old["Authorization"] not in log.text
        assert not engine.tasks
        with pytest.raises(ValueError, match="separate token"):
            SchedulerSettings.model_validate(
                wire.scheduler.config.model_dump() | {"management_token": wire.operator.token}
            )
        from seedrail_scheduler.rpc.scheduler_service import SchedulerService

        wire.scheduler = SchedulerService(
            engine, wire.scheduler.config.model_copy(update={"management_token": None}), wire.client
        )
        assert (await desk.get("workers")).status_code == 403


def test_monitor_permissions(tmp_path):
    """Keep logs and administrative controls independent.

    :param tmp_path: Local database root.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_access))
