"""Recheck one short-lived comparison without retaining commands or issuing writes."""

import asyncio
from datetime import UTC, date, datetime

from config_examples import send_action
from management_examples import issue_header, open_monitor
from rpc_scenarios import run_scenario
from seedrail_contracts.task_definitions import InstanceKey
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
)
from session_examples import PASSWORD, open_browser, sign_in
from unit.seeding.test_history_context import PATH, REFERENCE
from unit.seeding.test_seed_service import open_prices


def test_compare_history_stops(tmp_path):
    """Highlight newly dispatched replacements and forget obsolete observations.

    :param tmp_path: Isolated market desk.
    :returns: None.
    :raises AssertionError: A comparison becomes a second authorization or leaks private data.
    """

    async def review_dispatches(wire, engine, host):
        """Observe a waiting price task, a live dispatch and its completed execution.

        :param wire: Private HTTP network.
        :param engine: Active Scheduler.
        :param host: Market Worker.
        :returns: None.
        :raises AssertionError: The stop comparison or submission status is stale.
        """
        async with open_monitor(wire) as desk:
            publish, inputs = await open_prices(desk)
            await send_action(desk, "config/publish", publish, desk.admin)
            await send_action(desk, "seeders/run", dict(inputs, include=False))
            args = dict(inputs, end="2026-02-09", request_id="first")
            first = await send_action(desk, PATH, args)
            friday, monday = first["items"]
            key = InstanceKey('pricing("UK").prices', date(2026, 2, 6))
            assert not friday["requires_worker_stop"] and friday["latest_ever_dispatched"] is False
            assert monday["latest_ever_dispatched"] is None
            engine.commit_inputs(datetime.now(UTC), TaskControl(key, ControlAction.MARK_AS_READY))
            await send_action(
                desk,
                "config/publish",
                dict(publish, sequence=1, request_id="reactivate"),
                desk.admin,
            )
            stale = dict(args, confirmation=first["confirmation"], selected=[friday["key"]])
            assert (await desk.post(PATH, json=stale)).json()["code"] == "history_changed"
            second = dict(args, request_id="second")
            live = await send_action(desk, PATH, second, {REFERENCE: first["reference"]})
            assert live["context"]["sequence"] == 2
            expected = dict(
                official=1,
                sequence=1,
                stops_added=[friday["key"]],
                stops_removed=[],
                days=[dict(day=date, parameters="same") for date in ["2026-02-06", "2026-02-09"]],
            )
            assert live["changes"] == expected
            assert live["items"][0]["requires_worker_stop"] is True
            assert live["items"][0]["latest_ever_dispatched"] is True
            again = await send_action(desk, PATH, second, {REFERENCE: first["reference"]})
            assert again["changes"] is None and live["confirmation"] == again["confirmation"]
            assert again["reference"] != live["reference"]
            assert len(engine.tasks) == 1 and [
                row.execution_id for row in engine.list_bindings("market")
            ] == [1]
            engine.commit_inputs(datetime.now(UTC), ExecutionStarted(1), ExecutionFinished(1, 0))
            settled = await send_action(desk, PATH, second, {REFERENCE: live["reference"]})
            expected.update(sequence=2, stops_added=[], stops_removed=[friday["key"]])
            assert settled["changes"] == expected
            commit = dict(second, confirmation=settled["confirmation"], selected=[friday["key"]])
            endpoint = "/v1/management/history"
            wire.after = lambda: setattr(wire, "after", lambda: wire.drop.add(endpoint))
            lost = await send_action(desk, PATH, commit)
            assert lost["status"] == "pending" and len(engine.tasks) == 2
            assert not (await desk.get("operations?request_id=second", headers=desk.other)).json()[
                "items"
            ]
            revision = engine.read_revision()
            result = (await desk.get("operations?request_id=second")).json()
            (receipt,) = result["items"]
            assert receipt["source"] == engine.source and receipt["status"] == "registered"
            assert receipt["batch"] == lost["batch"] and receipt["days"] == [
                "2026-02-06",
                "2026-02-09",
            ]
            before, added = receipt["items"]
            assert before["execution_id"] == before["execution_number"] == 1
            assert before["latest_ever_dispatched"] is True and not before["requires_worker_stop"]
            assert added["latest_ever_dispatched"] is None
            assert (await send_action(desk, PATH, commit))["status"] == "registered"
            assert len(engine.versions[key]) == 2 and engine.read_revision() == revision
            for token in (first["reference"], live["reference"], settled["reference"]):
                assert token not in "\n".join(desk.service.db.iterdump())

    asyncio.run(run_scenario(tmp_path, review_dispatches))


def test_forget_history_summary(tmp_path, monkeypatch):
    """Use a simulated ten-minute boundary, a new login and an empty process cache.

    :param tmp_path: Private storage.
    :param monkeypatch: Override the monotonic reading in the comparison cache.
    :returns: None.
    :raises AssertionError: An expired or unauthorized observation is reused.
    """

    async def forget_history(wire, engine, host):
        """Compare the grant, source, daily keys and manually supplied input expressions.

        :param wire: Local RPC services.
        :param engine: Empty Scheduler.
        :param host: Worker.
        :returns: None.
        :raises AssertionError: A stale reference restores an old observation.
        """
        async with open_monitor(wire) as desk:
            publish, inputs = await open_prices(desk)
            await send_action(desk, "config/publish", publish, desk.admin)
            clock = 0
            prefix = "seedrail_management.seeding.history_changes."
            monkeypatch.setattr(prefix + "monotonic", lambda: clock)
            monkeypatch.setattr(prefix + "MAX_COMPARISONS", 2)
            first = await send_action(desk, PATH, inputs)
            clock = 120
            header = {REFERENCE: first["reference"]}
            second = await send_action(desk, PATH, inputs, header)
            assert second["changes"]["days"] == [dict(day=inputs["day"], parameters="same")]
            clock = 720
            third = await send_action(desk, PATH, inputs, {REFERENCE: second["reference"]})
            assert third["changes"] is None
            fourth = await send_action(desk, PATH, inputs)
            fifth = await send_action(desk, PATH, inputs)
            expired = await send_action(desk, PATH, inputs, {REFERENCE: third["reference"]})
            assert expired["changes"] is None
            changed = dict(inputs, parameters=dict(portfolio="US"))
            mismatch = await send_action(desk, PATH, changed, {REFERENCE: fifth["reference"]})
            assert mismatch["changes"] is None
            other = await send_action(
                desk, PATH, inputs, {**desk.other, REFERENCE: expired["reference"]}
            )
            assert other["changes"] is None
            same = await send_action(desk, PATH, inputs, {REFERENCE: expired["reference"]})
            assert same["changes"] is None
            old = await send_action(desk, PATH, inputs)
            refreshed = issue_header(
                desk.service.store, "alice", ["task_execute", "one_off_task_execute", "audit"]
            )
            desk.headers.update(refreshed)
            rotated = await send_action(desk, PATH, inputs, {REFERENCE: old["reference"]})
            assert rotated["changes"] is None
            assert not engine.tasks and fourth["confirmation"] == first["confirmation"]
            reference = rotated["reference"]
            service = desk.service.seed_service
            service.comparisons = type(service.comparisons)()
            assert (await send_action(desk, PATH, inputs, {REFERENCE: reference}))[
                "changes"
            ] is None

    asyncio.run(run_scenario(tmp_path, forget_history))


def test_restrict_history_tab(tmp_path):
    """Protect the same operator's other tab and consume a failed preview only once.

    :param tmp_path: Private desk and runtime.
    :returns: None.
    :raises AssertionError: The reference crosses a login or survives an invalid new date.
    """

    async def review_tabs(wire, engine, host):
        """Review prices under two independent browser sessions for Alice.

        :param wire: Authenticated local services.
        :param engine: Idle Scheduler.
        :param host: Market Worker.
        :returns: None.
        :raises AssertionError: A change summary is available outside the original scope.
        """
        async with (
            open_monitor(wire) as desk,
            open_browser(desk) as first,
            open_browser(desk) as second,
        ):
            publish, inputs = await open_prices(desk)
            await send_action(desk, "config/publish", publish, desk.admin)
            desk.service.sessions.set_password("alice", PASSWORD, reset=False)
            await sign_in(first)
            await sign_in(second)
            body = dict(inputs, task_names=["prices"])
            own = await send_action(first, PATH, body)
            other = await send_action(second, PATH, body, {REFERENCE: own["reference"]})
            assert other["changes"] is None
            same = await send_action(second, PATH, body, {REFERENCE: other["reference"]})
            assert same["changes"]["days"] == [dict(day=inputs["day"], parameters="same")]
            header = {REFERENCE: same["reference"]}
            altered = dict(body, deadline="2026-02-10T12:00:00Z")
            changed = await send_action(second, PATH, altered, header)
            assert changed["changes"] is None
            header = {REFERENCE: changed["reference"]}
            invalid = await second.post(PATH, json=dict(altered, end="2026-01-02"), headers=header)
            assert invalid.json()["code"] == "invalid_range"
            retry = await send_action(second, PATH, altered, header)
            assert retry["changes"] is None and not engine.tasks
            header = {REFERENCE: retry["reference"]}
            invalid = await second.post(PATH, json=dict(altered, day="Friday"), headers=header)
            assert invalid.status_code == 422
            repeated = await send_action(second, PATH, altered, header)
            assert repeated["changes"] is None and not engine.tasks

    asyncio.run(run_scenario(tmp_path, review_tabs))
