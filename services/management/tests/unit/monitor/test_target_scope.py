"""Verify that retry details do not widen folder or one-off permissions."""

import asyncio
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from management_examples import issue_header, open_monitor
from rpc_examples import make_seed
from rpc_scenarios import WireFaults, run_scenario
from seedrail_contracts.task_definitions import InstanceKey, TaskSpec, TaskState
from seedrail_management.management_command import parse_grants
from seedrail_scheduler.store.service_runtime import ServiceRuntime
from seedrail_worker.local_worker import LocalWorker
from target_examples import LIMITS, OPEN


async def review_access(wire: WireFaults, engine: ServiceRuntime, host: LocalWorker) -> None:
    """Read a restricted dependency, a continuation and an operator's private command.

    :param wire: Management-to-Scheduler channels.
    :param engine: Test database for the valuation desk.
    :param host: Local Worker with no business process.
    :returns: None.
    :raises AssertionError: The permission filter hides allowed actions or exposes protected data.
    """
    feed = make_seed(wire.root)
    report = make_seed(wire.root, 9)
    engine.commit_inputs(
        OPEN,
        replace(
            feed,
            scope=("", "restricted"),
            tasks=(replace(feed.tasks[0], initial_state=TaskState.PAUSED),),
        ),
        replace(report, scope=("", "uk"), tasks=(replace(report.tasks[0], retries=2),)),
        TaskSpec(
            InstanceKey("reports.seeder", OPEN.date()),
            task_id="seeder",
            initial_state=TaskState.PAUSED,
        ),
    )
    async with open_monitor(wire) as desk:
        audit = issue_header(desk.service.store, "observer", ["audit"])
        desk.service.sessions.replace_grants(parse_grants("bob", "task_execute@uk"))
        key = dict(task_instance_id="valuation", as_of_date="2026-02-09")
        response = await desk.get("instances/detail", params=key, headers=desk.other)
        row = response.raise_for_status().json()
        assert row["restricted"] and row["can_recover"]
        assert (
            row["decision"] is None
            and row["dependencies"] is None
            and "quotes" not in response.text
        )
        assert row["remaining_retries"] == row["normal_retries"] == 2
        assert row["reason"] == "restricted_dependency"
        # An undispatched member can be frozen while another batch member stops.
        with patch.object(engine, "switching", frozenset({report.tasks[0].key})):
            locked = await desk.get("instances/detail", params=key, headers=desk.other)
            pending = locked.raise_for_status().json()
            assert pending["restricted"] and pending["reason"] == "switching"
            assert not pending["actions"] and "quotes" not in locked.text
        assert row["registered_deadline"] is None and row["deadline"] is None
        seeder = dict(task_instance_id="reports.seeder", as_of_date=OPEN.date().isoformat())
        continuation = (await desk.get("instances/detail", params=seeder)).json()
        assert not continuation["can_recover"] and continuation["remaining_retries"] == 0
        assert (await desk.post("cascades/preview", json=dict(key=seeder))).status_code == 403
        item = dict(as_of_date="2026-02-09", argv=["check.exe", "holdings"], initial_state="Paused")
        preview = (await desk.post("temporary-tasks/preview", json=item)).raise_for_status().json()
        order = dict(preview_id=preview["preview_id"], request_id="holdings")
        temporary = (
            (await desk.post("temporary-tasks", json=order)).raise_for_status().json()["key"]
        )
        personal = (await desk.get("instances/detail", params=temporary)).raise_for_status().json()
        assert not personal["can_recover"] and personal["owner"] == "alice"
        assert personal["remaining_retries"] == personal["normal_retries"] == 0
        assert personal["priority"] == 2000 and personal["registered_deadline"] is None
        observer = await desk.get("instances/detail", params=temporary, headers=audit)
        limited = observer.raise_for_status().json()
        assert not limited["actions"] and LIMITS.isdisjoint(limited)
        assert "check.exe" not in observer.text
        assert (await desk.post("cascades/preview", json=dict(key=temporary))).status_code == 403
        assert not engine.list_bindings(host.name) and not engine.cascades


def test_control_scope(tmp_path: Path) -> None:
    """Exercise independent formal, audit and temporary rights through the same detail route.

    :param tmp_path: Private service roots.
    :returns: None.
    """
    with (
        patch("seedrail_scheduler.rpc.worker_sessions.datetime") as worker,
        patch("seedrail_scheduler.rpc.management_routes.datetime") as control,
    ):
        worker.now.return_value = control.now.return_value = OPEN
        asyncio.run(run_scenario(tmp_path, review_access))
