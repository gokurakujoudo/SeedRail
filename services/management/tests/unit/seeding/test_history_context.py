"""Keep replay identity, current publication and submission status independent."""

import asyncio
import json
from datetime import UTC, datetime

from config_examples import make_change, send_action
from management_examples import open_monitor
from rpc_scenarios import run_scenario
from scenarios.template_scenario import PRICING
from unit.seeding.test_seed_graph import publish_template
from unit.seeding.test_seed_service import open_prices

PATH = "seeders/history"
REFERENCE = "X-SeedRail-History-Reference"


def test_check_registration_origin(tmp_path):
    """Reject an origin from a replaced runtime without altering any assignments.

    :param tmp_path: Isolated management and scheduler journals.
    :returns: None.
    :raises AssertionError: An unverified source reaches the new runtime.
    """

    async def replay_ledger(wire, engine, host):
        """Recompute two UK ledger dates under today's pricing template.

        :param wire: Test-owned network.
        :param engine: Authorized runtime.
        :param host: Worker with no ledger slot reserved.
        :returns: None.
        :raises AssertionError: A replay changes a large integer or trusts another database.
        """
        async with open_monitor(wire) as desk:
            template = PRICING.replace("seeder.initial_state", "tasks.prices.initial_state")
            template += 'parameters.ledger.type: "int"\n'
            version = await publish_template(desk, "pricing", template)
            args = dict(portfolio="UK", ledger=9007199254740993)
            friday = make_change(**version, day="2026-12-11", parameters=args, include=False)
            await send_action(desk, "seeders/run", friday)
            desk_data = (await desk.get("seeders")).json()
            group = desk_data["groups"][0]
            source = group["history"][0]
            replay = make_change(
                **version,
                day=friday["day"],
                series=group["series"],
                origin=source["origin"],
                include=False,
            )
            query = dict(replay, end="2026-12-14")
            plan = await send_action(desk, PATH, query)
            assert plan["source"] == engine.source
            assert plan["context"] == dict(
                official=1, sequence=1, origin_day="2026-12-11", origin_official=1
            )
            assert desk_data["templates"][0]["sequence"] == 1
            assert datetime.fromisoformat(plan["observed_at"]).utcoffset() == UTC.utcoffset(None)
            expected = '{"ledger": 9007199254740993, "portfolio": "UK", "source": "exchange"}'
            assert [day["parameter_text"] for day in plan["days"]] == [expected, expected]
            old, new = plan["items"]
            assert old["before"]["parameter_text"] == old["after"]["parameter_text"] == expected
            assert new["before"] is None and new["after"]["parameter_text"] == expected
            assert not old["requires_worker_stop"] and not old["latest_ever_dispatched"]
            assert old["current_priority"] == old["before"]["priority"]
            assert new["latest_ever_dispatched"] is None
            assert plan["changes"] is None and plan["reference"] != plan["confirmation"]
            original = engine.read_revision()
            db = desk.service.db
            confirmed = dict(query, confirmation=plan["confirmation"])
            rejected = await desk.post(PATH, json=confirmed, headers={REFERENCE: plan["reference"]})
            assert rejected.status_code == 422 and rejected.json()["code"] == "invalid_selection"
            wrong = dict(query, confirmation=plan["reference"])
            assert (await desk.post(PATH, json=wrong)).json()["code"] == "history_changed"
            missing = dict(query, origin="removed")
            assert (await desk.post(PATH, json=missing)).json()["code"] == "series_changed"
            assert (await desk.post(PATH, json=dict(query, parameters=args))).json()[
                "code"
            ] == "series_changed"
            assert (await desk.post(PATH, json=dict(query, expressions={"ledger": "22"}))).json()[
                "code"
            ] == "series_changed"
            with db:
                db.execute("UPDATE seed_runs SET info=json_set(info,'$.runtime_source','retired')")
            for endpoint, data in (
                (PATH, confirmed),
                (PATH, query),
                ("seeders/graph", replay),
                ("seeders/run", replay),
            ):
                error = await desk.post(endpoint, json=data)
                assert error.status_code == 409 and error.json()["code"] == "series_changed", (
                    error.text
                )
            assert len(engine.tasks) == 1 and engine.read_revision() == original
            with db:
                db.execute(
                    "UPDATE seed_runs SET info=json_set(info,'$.runtime_source',?)",
                    (engine.source,),
                )

            def replace_ledger():
                """Change a saved binding after the last comparison reaches Scheduler.

                :returns: None.
                """
                with db:
                    db.execute("UPDATE seed_runs SET info=json_set(info,'$.parameters.ledger',7)")

            wire.after = replace_ledger
            assert (await desk.post(PATH, json=confirmed)).json()["code"] == "series_changed"
            assert engine.read_revision() == original
            assert db.execute("SELECT count(*) FROM seed_runs").fetchone()[0] == 1

    asyncio.run(run_scenario(tmp_path, replay_ledger))


def test_check_stop_support(tmp_path, monkeypatch):
    """Refuse confirmation when a previous Scheduler omits the active dispatch indicator.

    :param tmp_path: Independent service data.
    :param monkeypatch: Remove one field at the RPC boundary.
    :returns: None.
    :raises AssertionError: A missing stop assessment is read as zero.
    """

    async def check_upgrade(wire, engine, host):
        """Use the same confirmed submission against a legacy and current Scheduler.

        :param wire: Test services.
        :param engine: Empty scheduler.
        :param host: Worker.
        :returns: None.
        :raises AssertionError: Unsupported comparisons reach the write path.
        """
        async with open_monitor(wire) as desk:
            publish, inputs = await open_prices(desk)
            await send_action(desk, "config/publish", publish, desk.admin)
            plan = await send_action(desk, PATH, inputs)
            assert plan["context"] == dict(
                official=1, sequence=1, origin_day=None, origin_official=None
            )
            seed = desk.service.seed_service
            observe = seed.send_history
            confirmed = dict(inputs, confirmation=plan["confirmation"])

            async def old_reply(request):
                """Strip the stop flag at the wire boundary.

                :param request: Frozen registration proposal.
                :returns: Legacy observation.
                """
                result = await observe(request)
                result["items"][0].pop("requires_worker_stop")
                return result

            with monkeypatch.context() as patch:
                patch.setattr(seed, "send_history", old_reply)
                for payload in (inputs, confirmed):
                    failed = await desk.post(PATH, json=payload)
                    assert failed.status_code == 409
                    assert failed.json()["code"] == "history_upgrade_required"
            assert (
                not engine.tasks
                and not desk.service.db.execute("SELECT 1 FROM seed_runs").fetchone()
            )
            result = await send_action(desk, PATH, confirmed)
            assert result["status"] == "registered"
            info = json.loads(desk.service.db.execute("SELECT info FROM seed_runs").fetchone()[0])
            assert plan["reference"] not in str(info)
            assert info["actions"][0]["requires_worker_stop"] is False
            assert info["actions"][0]["latest_ever_dispatched"] is None

    asyncio.run(run_scenario(tmp_path, check_upgrade))
