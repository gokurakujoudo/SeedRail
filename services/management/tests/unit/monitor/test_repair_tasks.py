"""Reconcile Friday prices using a separately reviewed one-off run."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from management_examples import issue_header, open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted


async def run_repair(desk, ticket, name="repair", folder_id="", headers=None):
    """Preview a backup command and send the frozen private request.

    :param desk: Authenticated operations desk.
    :param ticket: Formal execution observation.
    :param name: Unique request name.
    :param folder_id: Requested destination folder.
    :param headers: Optional alternate operator.
    :returns: Preview refusal or final response.
    """
    body = dict(
        as_of_date="2026-02-06", folder_id=folder_id, argv=["backup.exe", "spot"], repair=ticket
    )
    preview = await desk.post("temporary-tasks/preview", json=body, headers=headers)
    if preview.is_error:
        return preview
    claim = dict(request_id=name, preview_id=preview.json()["preview_id"])
    return await desk.post("temporary-tasks", json=claim, headers=headers)


async def exercise_repair(wire, engine, host):
    """Prevent duplicate pricing, then distinguish a repaired output from the failed import.

    :param wire: Local HTTP transport.
    :param engine: Isolated pricing runtime.
    :param host: Market worker.
    :returns: None.
    """
    async with open_monitor(wire) as desk:
        engine.submit_batch("quotes", make_seed(wire.root))
        raw = (await desk.get("executions/1")).json()
        assert raw["repair_blocked"] and raw["repair"]["latest_id"] == 1
        assert (await run_repair(desk, raw["repair"], "early")).json()["code"] == "repair_in_flight"
        engine.commit_inputs(
            datetime.now(UTC), ExecutionStarted(1), ExecutionFinished(1, exit_code=2)
        )
        engine.submit_batch("nav", make_seed(wire.root, 9))
        assert engine.executions[2].state == "WaitDependency"
        raw = (await desk.get("executions/1")).json()
        ticket = raw["repair"]
        assert ticket["state"] == "Failure" and not raw["repair_blocked"]
        assert "repair" not in (await desk.get("executions/1", headers=desk.other)).json()
        only_temp = issue_header(desk.service.store, "reconciler", ["one_off_task_execute"])
        for header in (desk.other, only_temp):
            assert (await run_repair(desk, ticket, headers=header)).status_code == 403
        for field, value in [
            ("source", "another-database"),
            ("execution_id", 998),
            ("latest_id", 2),
            ("state", "Paused"),
            ("correction_count", 1),
        ]:
            response = await run_repair(desk, dict(ticket, **{field: value}), field)
            assert response.json()["code"] == "repair_changed"
        assert len(engine.executions) == 2
        result = (await run_repair(desk, ticket)).json()
        assert result["execution_id"] == 3 and result["key"]["task_instance_id"].startswith(
            "temporary."
        )
        engine.commit_inputs(
            datetime.now(UTC), ExecutionStarted(3), ExecutionFinished(3, exit_code=0)
        )
        assert (
            engine.executions[1].state == "Failure"
            and engine.executions[2].state == "WaitDependency"
        )
        child = (await desk.get("executions/3")).json()
        assert "repair" not in child and "backup.exe" not in str(child)
        assert child["repair_links"][0]["execution_id"] == 1
        assert child["repair_links"][0]["key"] == raw["key"]
        assert not (await desk.get("executions/3", headers=only_temp)).json().get("repair_links")
        assert not (await desk.get("executions/1", headers=desk.other)).json().get("repair_links")
        parent = (await desk.get("executions/1")).json()
        assert parent["repair_links"][0]["execution_id"] == 3
        response = await run_repair(
            desk, dict(ticket, execution_id=3, latest_id=3, state="Success"), "forged"
        )
        assert response.json()["code"] == "repair_changed"
        control = dict(
            key=raw["key"],
            request_id="close",
            action="mark_as_success",
            expected_version=0,
            expected_execution_id=1,
            expected_correction=0,
            expected_state="Failure",
            reason="Verified feed against exchange close.",
        )
        assert (await desk.post("operations", json=control)).json()["state"] == "ManuallySucceeded"
        assert engine.executions[1].exit_code == 2 and engine.executions[2].worker == "market"
        assert (await run_repair(desk, ticket, "late")).json()["code"] == "repair_changed"


def test_quote_repair(tmp_path):
    """Require a separate decision after importing prices from a backup feed.

    :param tmp_path: Test-owned service directory.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_repair))


def test_reject_misdirected_repair(tmp_path):
    """Reject an out-of-scope copy, even for operators with root access.

    :param tmp_path: Test-owned service directory.
    :returns: None.
    """

    async def check_scope(wire, engine, host):
        """Use a formal command registered under a different trading desk.

        :param wire: Local HTTP transport.
        :param engine: Isolated runtime.
        :param host: Market worker.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            engine.submit_batch("quotes", replace(make_seed(wire.root), scope=("", "trading")))
            engine.commit_inputs(
                datetime.now(UTC), ExecutionStarted(1), ExecutionFinished(1, exit_code=2)
            )
            ticket = (await desk.get("executions/1")).json()["repair"]
            assert (await run_repair(desk, ticket)).json()["code"] == "repair_changed"
            assert len(engine.executions) == 1
            seed = make_seed(wire.root, 9)
            seeder = replace(seed.tasks[0], task_id="seeder", argv=("internal", "platform-ticket"))
            engine.submit_batch("next_day", replace(seed, tasks=(seeder,)))
            protected = await desk.get("executions/2")
            assert "repair" not in protected.json() and "platform-ticket" not in protected.text
            forged = dict(ticket, execution_id=2, latest_id=2, state="WaitDependency")
            assert (await run_repair(desk, forged, "next")).json()["code"] == "repair_changed"

    asyncio.run(run_scenario(tmp_path, check_scope))


def test_pricing_wakeup(tmp_path):
    """Block a copy after a due wake-up has dispatched the source in the same request.

    :param tmp_path: Test-owned service directory.
    :returns: None.
    """

    async def check_retry(wire, engine, host):
        """Move the frozen replay clock past the source's earliest run time.

        :param wire: Local HTTP transport.
        :param engine: Isolated runtime.
        :param host: Market worker.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            seed = make_seed(wire.root)
            at = datetime.now(UTC)
            item = replace(
                seed.tasks[0], not_before=at + timedelta(minutes=3), timeout=timedelta(seconds=6)
            )
            engine.submit_batch("quotes", replace(seed, tasks=(item,)), at=at)
            observed = (await desk.get("executions/1")).json()
            assert observed["repair_timeout"] == 6
            assert observed["repair"]["state"] == "WaitTime"
            with patch("seedrail_scheduler.rpc.management_routes.datetime") as clock:
                clock.now.return_value = at + timedelta(minutes=5)
                result = await run_repair(desk, observed["repair"])
            assert result.json()["code"] == "repair_changed"
            assert len(engine.executions) == 1 and engine.executions[1].worker == "market"

    asyncio.run(run_scenario(tmp_path, check_retry))
