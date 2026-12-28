"""Recover lost acknowledgements without creating a second market close."""

import asyncio
from datetime import UTC, date, datetime

from config_examples import make_change, send_action
from management_examples import open_monitor
from rpc_scenarios import run_scenario
from scenarios.template_scenario import PRICING
from seedrail_contracts.task_definitions import InstanceKey
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
)


def test_restore_friday_receipt(tmp_path, monkeypatch):
    """Recover a lost receipt and automatically create the next day's link.

    :param monkeypatch: Simulated snapshot boundary during evaluation.
    :param tmp_path: Private databases and local Worker directory.
    :returns: None.
    :raises AssertionError: A retry duplicates tasks or loses an acknowledged date.
    """

    async def replay_quotes(wire, engine, host):
        """Drop only the reply after the Scheduler has committed Friday.

        :param wire: In-process transport.
        :param engine: Real scheduler journal.
        :param host: Connected Worker.
        :returns: None.
        :raises AssertionError: A missing acknowledgement loses the new link.
        """
        async with open_monitor(wire) as desk:
            source = PRICING.replace("seeder.initial_state", "tasks.prices.initial_state")
            main = await send_action(desk, "config/import", make_change(source=source), desk.admin)
            await send_action(
                desk,
                "config/publish",
                dict(
                    template="pricing",
                    head=main["version"],
                    active=True,
                    sequence=0,
                    request_id="activate",
                ),
                desk.admin,
            )
            body = make_change(
                version=main["version"], parameters=dict(portfolio="HK"), day="2026-02-06"
            )
            import json
            from hashlib import sha256

            key = sha256(json.dumps(["manager", "", body["request_id"]]).encode()).hexdigest()
            wire.drop.add("/v1/management/seeds/" + key)
            assert (await send_action(desk, "seeders/run", body, desk.admin))["status"] == "pending"
            assert len(engine.tasks) == 2
            wire.drop.add("/v1/management/seeds/" + key)
            assert (await desk.get("seeders")).json()["groups"][0]["link"]["status"] == "pending"
        async with open_monitor(wire) as desk:
            snapshot = (await desk.get("seeders")).json()["groups"][0]
            assert snapshot["link"]["status"] == "registered"
            friday = engine.tasks[InstanceKey('pricing("HK").seeder', date(2026, 2, 6))]
            headers = {"Authorization": "Bearer " + dict(friday.spec.env)["SEEDRAIL_CONTINUATION"]}
            delivery = desk.service.seed_service.delivery
            from unittest.mock import patch as mock_call

            params = dict(execution_id=friday.active_id, source=engine.source)
            for response, status in [
                ({"error": "portfolio no longer valid"}, "invalid_expression"),
                ({"enabled": False}, "inactive_group"),
            ]:
                with mock_call(
                    "seedrail_management.seeding.seed_preview.run_preview", return_value=response
                ):
                    assert (await desk.get("seeders/preview", params=params)).json()[
                        "status"
                    ] == status
            with mock_call(
                "seedrail_management.seeding.seed_preview.read_publication",
                side_effect=[dict(official=1, source=source), None],
            ):
                assert (await desk.get("seeders/preview", params=params)).status_code == 409
            original = delivery.read_runtime
            observed = await original()
            callback = dict(day="2026-02-09", execution=friday.active_id)
            path = "seeders/advance"
            raw = '{"day":"2026-02-09","execution":1,"execution":2}'
            assert (await desk.post(path, content=raw, headers=headers)).status_code == 422
            invalid = [dict(day=callback["day"]), None, [], dict(callback, extra="wrong")]
            invalid += [
                dict(callback, execution=value)
                for value in (None, 0, -1, True, float(friday.active_id), str(friday.active_id))
            ]
            for item in invalid:
                response = await desk.post(path, json=item, headers=headers)
                assert response.status_code in {403, 422}, (item, response.text)
            other = dict(callback, execution=friday.active_id + 1)
            assert (await desk.post(path, json=other, headers=headers)).status_code == 409
            assert len(engine.tasks) == 2
            with mock_call.object(
                delivery, "read_runtime", return_value=dict(observed, source="other")
            ):
                assert (await desk.post(path, json=callback, headers=headers)).status_code == 409
            replies = iter([observed, dict(observed, items=[])])

            async def read_changed_runtime():
                """Simulate a cancellation while the Friday preview was evaluating.

                :returns: Two consecutive committed Scheduler snapshots.
                :raises StopIteration: An unexpected extra check ran.
                """
                return next(replies)

            with monkeypatch.context() as patch:
                patch.setattr(delivery, "read_runtime", read_changed_runtime)
                assert (await desk.post(path, json=callback, headers=headers)).status_code == 409
            with mock_call.object(
                delivery, "read_runtime", side_effect=[observed, dict(observed, source="replaced")]
            ):
                assert (await desk.post(path, json=callback, headers=headers)).status_code == 409
            db = desk.service.store.db
            wire.after = lambda: db.execute("DELETE FROM seed_publications")
            changed = dict(body, request_id="changed")
            assert (
                await desk.post("seeders/run", json=changed, headers=desk.admin)
            ).status_code == 409
            db.rollback()
            outcome = await send_action(desk, path, callback, headers)
            assert outcome["status"] == "registered" and outcome["series"] == snapshot["series"]
            assert len(engine.tasks) == 4
            import httpx

            child = db.execute("SELECT id FROM seed_runs WHERE parent!=''").fetchone()[0]
            wire.drop.add("/v1/management/seeds/" + child)
            assert (await desk.get("seeders/preview", params=params)).json()["status"] == "pending"
            with mock_call(
                "seedrail_management.seeding.seed_preview.send_message",
                return_value=httpx.Response(200, json={"source": "other"}),
            ):
                assert (await desk.get("seeders/preview", params=params)).status_code == 409
            eid = friday.active_id
            engine.commit_inputs(
                datetime.now(UTC), ExecutionStarted(eid), ExecutionFinished(eid, 0)
            )
            snapshot = (await desk.get("seeders")).json()["groups"][0]
            assert snapshot["link"]["target"] == "2026-02-10" and snapshot["status"] == "active"
            assert len(snapshot["history"]) == 2
            delivery = desk.service.seed_service.delivery
            assert await delivery.send_batch("missing") == "pending"
            from seedrail_contracts.rpc_messages import SeedDocument

            assert (
                await delivery.send_batch("wrong", SeedDocument(friday.source), source="old")
                == "rejected"
            )
            assert await delivery.send_batch("duplicate", SeedDocument(friday.source)) == "rejected"

            monday = engine.tasks[InstanceKey('pricing("HK").seeder', date(2026, 2, 9))]
            engine.commit_inputs(
                datetime.now(UTC), ExecutionFinished(monday.active_id, error="Outage.")
            )
            key = friday.spec.key
            engine.commit_inputs(datetime.now(UTC), TaskControl(key, ControlAction.FORCE_RERUN))
            assert engine.tasks[key].task_instance_version == 0
            assert (await desk.post(path, json=callback, headers=headers)).status_code == 409
            second = engine.tasks[key].active_id
            engine.commit_inputs(
                datetime.now(UTC), ExecutionFinished(second, error="Worker stopped.")
            )
            assert engine.tasks[key].active_id is None
            engine.commit_inputs(
                datetime.now(UTC), TaskControl(key, ControlAction.FORCE_RERUN, priority=8000)
            )
            latest = engine.tasks[key]
            assert latest.task_instance_version == 1 and latest.source == friday.source
            assert (await desk.post(path, json=callback, headers=headers)).status_code == 409
            assert len(engine.tasks) == 4
            result = await send_action(
                desk, path, dict(callback, execution=latest.active_id), headers
            )
            assert result["status"] == "registered" and result["reason"] == "existing_seeder"

    asyncio.run(run_scenario(tmp_path, replay_quotes))
