"""Follow a late correction while the portfolio desk shares a single slot."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime

from management_examples import open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_contracts.task_definitions import DependencyGroup, DependencyRule, TaskDependency
from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted


async def exercise_pricing(wire, engine, host):
    """Compare candidate feeds with the original release evidence after withdrawal.

    :param wire: Local HTTP hosts.
    :param engine: Pricing Scheduler.
    :param host: Single-slot Worker.
    :returns: None.
    """
    async with open_monitor(wire) as desk:
        friday = make_seed(wire.root)
        engine.submit_batch("quotes", friday)
        engine.commit_inputs(
            datetime.now(UTC), ExecutionStarted(1), ExecutionFinished(1, exit_code=0)
        )
        monday = make_seed(wire.root, 9)
        portfolio = monday.tasks[0]
        backup = replace(friday.tasks[0].key, task_instance_id="secondary")
        either = DependencyGroup(DependencyRule.ANY, (TaskDependency(backup), portfolio.depends))
        engine.submit_batch("monday", replace(monday, tasks=(replace(portfolio, depends=either),)))
        first = (await desk.get("executions/2")).json()
        assert first["worker"] == "market" and len(first["inputs"]) == 1
        request = dict(as_of_date="2026-02-09", argv=["holdings.exe", "A"])
        preview = (await desk.post("temporary-tasks/preview", json=request)).json()
        confirm = dict(request_id="adhoc", preview_id=preview["preview_id"])
        receipt = (await desk.post("temporary-tasks", json=confirm)).json()
        waiting = (await desk.get("instances/detail", params=receipt["key"])).json()
        assert waiting["state"] == "Ready" and waiting["workers"][0]["reason"] == "full"
        key = dict(task_instance_id="quotes", as_of_date="2026-02-06")
        revoke = dict(
            key=key,
            expected_version=0,
            action="abolish",
            request_id="revoke",
            expected_execution_id=1,
            expected_state="Success",
            expected_correction=0,
        )
        assert (await desk.post("operations", json=revoke)).json()["state"] == "Abolished"
        engine.submit_batch("tuesday", make_seed(wire.root, 10))
        records = (await desk.get("instances?group=prices.A")).json()["items"]
        days = {
            r["key"]["as_of_date"]: r
            for r in records
            if r["key"]["task_instance_id"] == "valuation"
        }
        approved = days["2026-02-09"]
        assert len(approved["dependencies"]["children"]) == 2
        assert approved["inputs"] == first["inputs"]
        assert approved["inputs"][0]["execution_number"] == 1
        trace = f"executions/2/dispatch?source={engine.source}"
        frozen = (await desk.get(trace)).json()
        assert frozen["frame"] and frozen["access_stamp"] and frozen["dispatched"]
        assert frozen["revision"] > frozen["frame"]
        consumers = (await desk.get(f"executions/1/dispatch?source={engine.source}")).json()
        assert [node["execution_id"] for node in consumers["items"]] == [1, 2]
        rule, missing, used = frozen["conditions"]
        assert rule["matched_count"] == 1 and rule["used"] and not rule["settled"]
        assert missing["reason"] == "missing" and missing["execution_id"] is None
        assert used["state"] == "Success" and used["corrected_state"] == "Abolished"
        assert used["execution_id"] == 1 and used["path"] == [1] and used["used"]
        assert frozen["items"][0]["parents"][1]["offset"] == 2
        assert frozen["items"][2]["corrected_at"]
        page = (await desk.get(trace + "&offset=2&limit=1&cells=1")).json()
        assert page["truncated"] and page["conditions"] == [used]
        current = (await desk.get(trace + "&mode=current")).json()
        assert current["conditions"][2]["state"] == "Abolished"
        assert current["frame"] is None and not current["conditions"][2]["used"]
        assert (await desk.get("executions/2/dispatch?source=other")).status_code == 409
        assert (await desk.get(trace.replace("/2/", "/999/"))).status_code == 404
        assert days["2026-02-10"]["state"] == "WaitDependency"
        assert days["2026-02-10"]["decision"]["verdict"] == "IMPOSSIBLE"
        engine.commit_inputs(
            datetime.now(UTC), ExecutionStarted(2), ExecutionFinished(2, exit_code=0)
        )
        assert (await desk.get("executions/3")).json()["worker"] == "market"


def test_pricing_evidence(tmp_path):
    """Distinguish the released valuation from tomorrow's blocked run.

    :param tmp_path: Test-owned journals.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_pricing))
