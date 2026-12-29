"""Recover a holiday-spanning valuation window without cancelling later continuations."""

import asyncio
from datetime import UTC, date, datetime

import pytest
from config_examples import send_action
from management_examples import open_monitor
from rpc_scenarios import run_scenario
from seedrail_contracts.task_definitions import InstanceKey
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionStarted,
    ExecutionSuperseded,
    TaskControl,
)
from seedrail_scheduler.store.service_runtime import ServiceRuntime
from unit.seeding.test_seed_service import open_prices


def test_backfill_weekend(tmp_path):
    """Replace a selected Friday and add Monday in a single, repeatable submission.

    :param tmp_path: Test-owned desk and scheduler journals.
    :returns: None.
    :raises AssertionError: A skipped row, future continuation or retry is modified.
    """

    async def import_holdings(wire, engine, host):
        """Check the comparison and receipt using the real desk routes.

        :param wire: Private HTTP link.
        :param engine: Local scheduler.
        :param host: Market execution host.
        :returns: None.
        :raises AssertionError: A date lands outside the selection.
        """
        async with open_monitor(wire) as desk:
            publish, first = await open_prices(desk)
            await send_action(desk, "config/publish", publish, desk.admin)
            await send_action(desk, "seeders/run", first, desk.admin)
            path = "seeders/history"
            args = dict(first, end="2026-02-09", include=False, request_id="weekend")
            review = await send_action(desk, path, args, desk.admin)
            friday, monday = review["items"]
            assert friday["version"] == 0 and friday["state"] == "Paused"
            assert friday["same"] and friday["updated"]
            assert friday["rule_effects"]["before"] == friday["rule_effects"]["after"]
            assert "rule_effects" not in friday["before"] and "rule_effects" not in friday["after"]
            assert monday["rule_effects"]["before"]["reason"] == "missing_task"
            assert monday["rule_effects"]["after"]["tasks"][0]["key"] == {
                "task_instance_id": monday["task"],
                "as_of_date": monday["day"],
            }
            repeated = await send_action(desk, path, args, desk.admin)
            assert repeated["confirmation"] == review["confirmation"]
            assert monday["day"] == "2026-02-09" and monday["version"] is None
            assert len(engine.tasks) == 2
            commit = dict(args, confirmation=review["confirmation"], selected=[friday["key"]])
            result = await send_action(desk, path, commit, desk.admin)
            assert result["status"] == "registered"
            assert (await send_action(desk, path, commit, desk.admin))["status"] == "registered"
            key = InstanceKey('pricing("UK").prices', date(2026, 2, 6))
            assert len(engine.versions[key]) == 2
            assert len(engine.tasks) == 3
            assert engine.tasks[key].phase == "Paused"
            assert engine.executions[engine.tasks[key].attempts[0]].attempt == 1
            options = dict(args, request_id="later", deadline="2031-03-03T12:00:00+08:00")
            second = await send_action(desk, path, options, desk.admin)
            rerun = dict(options, confirmation=second["confirmation"], selected=[monday["key"]])
            await send_action(desk, path, rerun, desk.admin)
            newest = engine.tasks[InstanceKey(key.task_instance_id, date(2026, 2, 9))]
            assert newest.spec.deadline == datetime(2031, 3, 3, 4, tzinfo=UTC)
            assert newest.source.as_of_date == newest.spec.key.as_of_date
            assert len(engine.versions[key]) == 2 and not engine.tasks[key].spec.deadline
            assert (
                engine.tasks[
                    InstanceKey('pricing("UK").seeder', key.as_of_date)
                ].task_instance_version
                == 0
            )

    asyncio.run(run_scenario(tmp_path, import_holdings))


@pytest.mark.parametrize("started", [False, True], ids=["dispatched", "started"])
def test_wait_for_entire_window(tmp_path, started):
    """Recover two linked business dates across a crash while waiting for a trading host.

    :param tmp_path: Separate local journals.
    :param started: Whether the Friday command has reported its start.
    :returns: None.
    :raises AssertionError: Monday activates before the old Friday stops.
    """

    async def restart_desk(wire, engine, host):
        """Persist the reservation before reopening the Scheduler.

        :param wire: Service transport with one lost response.
        :param engine: Registration store.
        :param host: Quote processor.
        :returns: None.
        :raises AssertionError: A receipt or held reservation is lost during replay.
        """
        async with open_monitor(wire) as desk:
            publish, first = await open_prices(desk)
            await send_action(desk, "config/publish", publish, desk.admin)
            await send_action(desk, "seeders/run", dict(first, include=False), desk.admin)
            friday = InstanceKey('pricing("UK").prices', date(2026, 2, 6))
            monday = InstanceKey(friday.task_instance_id, date(2026, 2, 9))
            path = "seeders/history"
            args = dict(first, end="2026-02-09", include=False, request_id="after-crash")
            initial = await send_action(desk, path, args, desk.admin)
            engine.commit_inputs(
                datetime.now(UTC), TaskControl(friday, ControlAction.MARK_AS_READY)
            )
            assert engine.executions[1].dispatched_at
            if started:
                engine.commit_inputs(datetime.now(UTC), ExecutionStarted(1))
            state = "Running" if started else "Ready"
            assert engine.tasks[friday].state == engine.executions[1].state == state
            assert (engine.executions[1].started_at is not None) is started
            assert [e.execution_id for e in engine.list_bindings("market")] == [1]
            replace = [initial["items"][0]["key"]]
            stale = dict(args, confirmation=initial["confirmation"], selected=replace)
            assert (await desk.post(path, headers=desk.admin, json=stale)).status_code == 409
            current = await send_action(desk, path, args, desk.admin)
            assert current["items"][0]["worker"] == "market"
            commit = dict(stale, confirmation=current["confirmation"])
            accepted = await send_action(desk, path, commit, desk.admin)
            assert accepted["status"] == "waiting"
            assert [e.execution_id for e in engine.list_bindings("market")] == [1]
            assert set(engine.switching) == {friday, monday} and monday not in engine.tasks
            assert (
                await desk.post(path, headers=desk.admin, json=dict(commit, selected=[]))
            ).status_code == 409
            assert (
                await desk.post(path, headers=desk.admin, json=dict(args, request_id="race"))
            ).status_code == 409
            with ServiceRuntime(wire.scheduler.config.database) as recovered:
                assert set(recovered.switching) == {friday, monday}
                assert monday not in recovered.tasks
                assert [e.execution_id for e in recovered.list_bindings("market")] == [1]
                assert (recovered.executions[1].started_at is not None) is started
                recovered.commit_inputs(datetime.now(UTC), ExecutionSuperseded(1))
                assert not recovered.switching
                assert not recovered.list_bindings("market")
                assert recovered.tasks[monday].task_instance_version == 0
                assert recovered.tasks[friday].task_instance_version == 1
                assert recovered.tasks[friday].source.as_of_date == friday.as_of_date
                assert recovered.tasks[monday].source.as_of_date == monday.as_of_date

    asyncio.run(run_scenario(tmp_path, restart_desk))


def test_check_history_selection(tmp_path):
    """Block a mistaken range, locked portfolio change or tampered choice.

    :param tmp_path: Standalone Management state.
    :returns: None.
    :raises AssertionError: An invalid command reaches the engine.
    """

    async def check_window(wire, engine, host):
        """Exercise public preview validation and confirm a same-day continuation.

        :param wire: Local services.
        :param engine: Scheduler instance registry.
        :param host: Pricing desk.
        :returns: None.
        :raises AssertionError: A rejected request modifies the running portfolio.
        """
        async with open_monitor(wire) as desk:
            publish, first = await open_prices(desk)
            path = "seeders/history"
            assert (await desk.post(path, headers=desk.admin, json=first)).status_code == 409
            await send_action(desk, "config/publish", publish, desk.admin)
            for fields in [
                dict(end="2026-02-01"),
                dict(end="2026-02-09", include=True),
                dict(deadline="2026-02-09T18:00"),
                dict(parameters={}),
                dict(expressions={"source": "1/0"}),
                dict(day="2026-02-07", end="2026-02-08"),
            ]:
                response = await desk.post(path, headers=desk.admin, json=dict(first, **fields))
                assert response.status_code == 422, response.text
            assert (
                await desk.post(path, headers=desk.admin, json=dict(first, series="invalid"))
            ).status_code == 409
            assert not engine.tasks
            plan = await send_action(desk, path, first, desk.admin)
            confirmed = dict(first, confirmation=plan["confirmation"])
            assert (
                await desk.post(
                    path, headers=desk.admin, json=dict(confirmed, selected=["unknown"])
                )
            ).status_code == 422
            assert (await send_action(desk, path, confirmed, desk.admin))["status"] == "registered"
            again = dict(first, request_id="retry")
            new = await send_action(desk, path, again, desk.admin)
            keep = dict(again, confirmation=new["confirmation"])
            before = engine.read_revision()
            first_keep = await send_action(desk, path, keep, desk.admin)
            assert first_keep["status"] == "unchanged"
            assert await send_action(desk, path, keep, desk.admin) == first_keep
            assert len(engine.tasks) == 1 and engine.read_revision() == before
            recorded = (await desk.get("seeders")).json()["groups"][0]["history"][0]
            action = recorded["actions"][0]
            assert action["decision"] == "choose" and action["choice"] == "kept"
            assert action["version"] == action["target"] == 0
            assert action["state"] == "Paused" and action["outcome"] is None
            assert action["execution"] == action["execution_number"] == 1
            continuation = dict(
                first, request_id="resume", include=True, deadline="2031-01-01T12:00:00Z"
            )
            new = await send_action(desk, path, continuation, desk.admin)
            await send_action(
                desk, path, dict(continuation, confirmation=new["confirmation"]), desk.admin
            )
            assert len(engine.tasks) == 2
            friday = engine.tasks[InstanceKey('pricing("UK").seeder', date(2026, 2, 6))]
            grant = dict(friday.spec.env)["SEEDRAIL_CONTINUATION"]
            assert friday.active_id and engine.executions[friday.active_id].dispatched_at
            same = await send_action(
                desk, path, dict(continuation, request_id="verify-link"), desk.admin
            )
            link = next(r for r in same["items"] if r["task"] == 'pricing("UK").seeder')
            assert link["same"] and grant not in str(same)
            target = date.fromisoformat(friday.spec.argv[-1]).isoformat()
            assert target == "2026-02-09"
            response = await send_action(
                desk,
                "seeders/advance",
                dict(day=target, execution=friday.active_id),
                {"Authorization": "Bearer " + grant},
            )
            assert response["status"] == "registered"
            monday = date.fromisoformat(target)
            assert InstanceKey('pricing("UK").seeder', monday) in engine.tasks
            assert InstanceKey('pricing("UK").prices', monday) in engine.tasks

    asyncio.run(run_scenario(tmp_path, check_window))
