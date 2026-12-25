"""A stale Worker row must never stop a later assignment."""

import asyncio
from datetime import UTC, date, datetime

from management_examples import issue_header, open_monitor
from rpc_scenarios import run_scenario
from seedrail_contracts.seed_batches import SeedBatch
from seedrail_contracts.task_definitions import InstanceKey, TaskSpec
from seedrail_management.management_command import parse_grants
from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted


def test_worker_activity(tmp_path):
    """Expose matching desk rows and reject an old dispatch sequence.

    :param tmp_path: Isolated persistence.
    :returns: None.
    :raises AssertionError: The wrong dispatch receives a stop request.
    """

    async def inspect_quotes(wire, engine, host):
        """Read one reservation before any remote acknowledgement.

        :param wire: Private HTTP transport.
        :param engine: Live test scheduler.
        :param host: Simulated trading host.
        :returns: None.
        :raises AssertionError: The row is missing or the wrong command is affected.
        """
        async with open_monitor(wire) as desk:
            key = InstanceKey("closing.quotes", date(2026, 11, 3))
            engine.commit_inputs(datetime.now(UTC), TaskSpec(key, argv=("quotes",)))
            data = (await desk.get("workers", params={"name": "market"})).json()
            assert data["current"][0]["execution_id"] == 1
            binding = dict(worker="market", execution_id=1, dispatch_seq=2)
            payload = dict(
                request_id="old",
                expected_source=engine.source,
                expected_version=0,
                key=data["current"][0]["key"],
                action="cancel",
                guarded_binding=binding,
            )
            answer = await desk.post("operations", json=payload)
            assert answer.json().get("status") == "rejected"
            assert not engine.executions[1].stop_reason
            assert (
                await desk.post("operations", json=dict(payload, action="skip"))
            ).status_code == 422
            assert (
                await desk.post("operations", json=dict(payload, expected_source=None))
            ).status_code == 409
            binding["dispatch_seq"] = 1
            answer = await desk.post("operations", json=dict(payload, request_id="actual"))
            assert answer.json()["status"] == "stopping"
            assert engine.executions[1].stop_reason
            duplicate = await desk.post("operations", json=dict(payload, request_id="duplicate"))
            assert (
                duplicate.json()["status"] == "rejected"
                and "already stopping" in duplicate.json()["reason"]
            )
            expired = await desk.post(
                "operations",
                json=dict(
                    payload, request_id="expired", guarded_binding=dict(binding, execution_id=9)
                ),
            )
            assert expired.json()["status"] == "rejected" and "ended" in expired.json()["reason"]
            user = issue_header(desk.service.store, "read", ["task_view"])
            assert not (await desk.get("workers", params={"name": "market"}, headers=user)).json()[
                "current"
            ][0]["can_stop"]

    asyncio.run(run_scenario(tmp_path, inspect_quotes))


def test_filter_worker_history(tmp_path):
    """Count only a regional desk's executions on a shared trading host.

    :param tmp_path: Test-owned service state.
    :returns: None.
    :raises AssertionError: Another desk or machine capacity leaks into a regional view.
    """

    async def audit_book(wire, engine, host):
        """Open two regional portfolios and review the completed London run.

        :param wire: Local endpoint transport.
        :param engine: Reservation journal.
        :param host: Shared host.
        :returns: None.
        :raises AssertionError: The reserved execution is missing from its authorized history.
        """
        async with open_monitor(wire) as desk:
            token = desk.service.store.set_access(parse_grants("trader", "task_execute@uk"))
            headers = {"Authorization": "Bearer " + token}
            params = dict(name="market")
            assert not (await desk.get("workers", headers=headers)).json()["items"]
            assert (await desk.get("workers", headers=headers, params=params)).status_code == 404
            day = date(2026, 11, 6)
            for book in ("uk", "us"):
                key = InstanceKey(book + ".quotes", day)
                task = TaskSpec(key, argv=("quotes", book), task_id="quotes")
                batch = SeedBatch(
                    1,
                    book,
                    day,
                    "quotes",
                    "quotes." + book,
                    "v2",
                    (),
                    (task,),
                    scope=("", "books", book),
                )
                engine.commit_inputs(datetime.now(UTC), batch)
                if book == "uk":
                    engine.commit_inputs(
                        datetime.now(UTC), ExecutionStarted(1), ExecutionFinished(1, 0)
                    )
            current = (await desk.get("workers", headers=headers, params=params)).json()
            assert current["limited"] and not current["current"]
            assert set(current["items"][0]) == {"name", "connected", "heartbeat"}
            assert current["total"] == 1 and current["history"][0]["state"] == "Success"
            assert not current["history"][0]["can_stop"]
            assert "us.quotes" not in str(current)
            end = (await desk.get("workers", headers=headers, params=dict(params, offset=1))).json()
            assert end["total"] == 1 and not end["history"]
            other = (await desk.get("workers", params=params)).json()
            assert not other["limited"] and other["current"][0]["can_stop"]
            assert other["current"][0]["key"]["task_instance_id"] == "us.quotes"

    asyncio.run(run_scenario(tmp_path, audit_book))


def test_guard_cash_retry(tmp_path):
    """Keep a stale stop off a cash retry and retain its actual exit when cancellation loses.

    :param tmp_path: Isolated desk, scheduler and Worker directories.
    :returns: None.
    :raises AssertionError: A retry is cancelled by mistake or a late stop hides the result.
    """

    async def settle_cash(wire, engine, host):
        """Stop a specific assignment on the same host after an automatic retry.

        :param wire: Private HTTP transport.
        :param engine: Scheduler with one slot on the market node.
        :param host: Market Worker for this scenario.
        :returns: None.
        :raises AssertionError: A read-only caller, stale row or duplicate request changes work.
        """
        async with open_monitor(wire) as desk:
            key = InstanceKey("london.cash", date(2026, 11, 30))
            feed = TaskSpec(key, argv=("cash",), retries=1, expected_exit_codes=[0])
            engine.commit_inputs(datetime.now(UTC), feed)
            engine.commit_inputs(datetime.now(UTC), ExecutionStarted(1))
            rows = (await desk.get("workers?name=market")).raise_for_status().json()
            first = rows["current"][0]
            request = dict(
                key=first["key"],
                action="cancel",
                request_id="stop-first",
                expected_source=rows["source"],
                expected_version=first["version"],
                guarded_binding=dict(worker="market", execution_id=1, dispatch_seq=1),
            )
            engine.commit_inputs(datetime.now(UTC), ExecutionFinished(1, 2))
            engine.commit_inputs(datetime.now(UTC), ExecutionStarted(2))
            assert (
                engine.executions[1].state == "Failure" and engine.executions[2].state == "Running"
            )
            stale = (await desk.post("operations", json=request)).raise_for_status().json()
            assert stale["status"] == "rejected" and "ended" in stale["reason"]
            request.update(
                request_id="stop-retry",
                guarded_binding=dict(worker="market", execution_id=2, dispatch_seq=1),
            )
            denied = await desk.post("operations", json=request, headers=desk.viewer)
            assert denied.status_code == 403 and engine.executions[2].stop_reason is None
            stop = (await desk.post("operations", json=request)).raise_for_status().json()
            assert stop["status"] == "stopping" and stop["execution_id"] == 2
            assert [attempt.execution_id for attempt in engine.list_bindings("market")] == [2]
            engine.commit_inputs(datetime.now(UTC), ExecutionFinished(2, 0))
            revision = engine.read_revision()
            assert (await desk.post("operations", json=request)).json() == stop
            assert engine.read_revision() == revision and not engine.list_bindings("market")
            final = (await desk.get("operations/stop-retry")).raise_for_status().json()
            assert final["execution"]["state"] == "Success" and final["execution"]["finished_at"]
            assert engine.tasks[key].state == "Success"

    asyncio.run(run_scenario(tmp_path, settle_cash))
