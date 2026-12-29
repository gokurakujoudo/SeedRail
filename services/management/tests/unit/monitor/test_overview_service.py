"""Verify that overview counts and worker details respect the original desk scopes."""

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime

from management_examples import issue_header, open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_contracts.task_definitions import InstanceKey, TaskState
from seedrail_management.identity.folder_access import DeskIdentity
from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted

QUERY = "overview?start=2026-02-06&end=2026-02-06"


def test_observe_books(tmp_path):
    """Reject hidden books and stale permissions even with forged scope parameters.

    :param tmp_path: Isolated operations desk.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_books))


async def exercise_books(wire, engine, host):
    """Read two portfolios as a local dealer, a viewer and an auditor.

    :param wire: Private loopback transport.
    :param engine: London desk runtime.
    :param host: Local execution host.
    :returns: None.
    """
    async with open_monitor(wire) as desk:
        store = desk.service.store
        seed = make_seed(wire.root)
        engine.submit_batch("quote", replace(seed, scope=("", "uk")))
        engine.commit_inputs(
            datetime.now(UTC), ExecutionStarted(1), ExecutionFinished(1, exit_code=7)
        )
        hidden = replace(seed.tasks[0], key=InstanceKey("secret", seed.as_of_date))
        engine.submit_batch("fx", replace(seed, tasks=(hidden,), scope=("", "fx")))
        for folder in ("uk", "fx"):
            store.db.execute(
                "INSERT INTO template_folders VALUES(?,?,?,?,?)", (folder, "", folder, folder, "1")
            )
        local = DeskIdentity(principal="trader", rights=[], folders={"uk": ["task_execute"]})
        headers = {"Authorization": "Bearer " + store.set_access(local)}
        answer = await desk.get(QUERY + "&access=forged", headers=headers)
        assert answer.status_code == 200, answer.text
        data = answer.json()
        assert data["pending"] == data["total"] == 1 and sum(data["states"].values()) == 1
        assert data["scheduler"] is None and set(data["workers"][0]) == {
            "name",
            "connected",
            "heartbeat",
        }
        assert "secret" not in answer.text and "fx" not in str(data["folders"])
        observer = DeskIdentity(principal="london", rights=[], folders={"uk": ["task_view"]})
        limited = {"Authorization": "Bearer " + store.set_access(observer)}
        book = (await desk.get(QUERY + "&mode=all", headers=limited)).json()
        assert book["workers"] == data["workers"]
        scoped = (await desk.get(QUERY + "&folder=uk", headers=limited)).json()
        assert scoped["workers"] == book["workers"]
        # Changing the date filter does not disconnect an authorized host.
        past = await desk.get("overview?start=2026-01-01&end=2026-01-02", headers=limited)
        assert past.json()["workers"] == book["workers"]
        assert book["flow"] is None and not book["pending"] and not book["reasons"]
        assert book["items"] == [{"key": data["items"][0]["key"], "state": "Failure"}]
        assert (await desk.get(QUERY + "&folder=fx", headers=headers)).status_code == 403
        root = (await desk.get(QUERY + "&mode=all", headers=desk.viewer)).json()
        assert root["total"] == 2 and root["scheduler"]["frames"] > 0
        assert root["flow"] is None and not root["pending"] and not root["reasons"]
        assert all(set(i) == {"key", "state"} for i in root["items"])
        audit = (await desk.get(QUERY + "&folder=uk")).json()
        assert audit["flow"] and audit["scheduler"] and audit["pending"] == 1
        outside = (await desk.get("overview?start=2026-02-07&end=2026-02-09&mode=outside")).json()
        assert (
            outside["outside"] == 1
            and outside["pending"] == 0
            and not sum(outside["states"].values())
        )
        config = issue_header(store, "author", ["task_group_config_edit"])
        assert (await desk.get(QUERY, headers=config)).status_code == 403
        wire.after = lambda: issue_header(store, "trader", [])
        revoked = await desk.get(QUERY, headers=headers)
        assert revoked.status_code == 401 and "states" not in revoked.json()


def test_continuation_health(tmp_path):
    """Keep backfills without a successor separate from an actual broken chain.

    :param tmp_path: Private daily NAV journals.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, observe_nav))


async def observe_nav(wire, engine, host):
    """Distinguish a paused successor, a missing successor and a disabled group.

    :param wire: Authenticated HTTP applications.
    :param engine: Business execution store.
    :param host: Market host.
    :returns: None.
    """
    async with open_monitor(wire) as desk:
        db = desk.service.store.db
        seed = make_seed(wire.root)
        for name in ("active", "disabled", "broken", "paused", "none", "off", "retired"):
            if name != "off":
                db.execute("INSERT INTO seed_publications VALUES(?,?)", (name, name))
                raw = "enabled: False" if name == "disabled" else "enabled: True"
                db.execute(
                    "INSERT INTO template_versions VALUES(?,?,NULL,NULL,1,'author',?,'s','','')",
                    (name, name, raw),
                )
            info = dict(
                runtime_source="previous-ledger" if name == "retired" else engine.source,
                template=name,
                group=name + "()",
                parameters={},
                day="2026-02-06",
                include=name != "none",
                scope=[""],
                seeder={},
            )
            db.execute(
                "INSERT INTO seed_runs VALUES(?,?,NULL,?,'accepted','f',NULL)",
                (name, name, json.dumps(info)),
            )
            if name in ("paused", "active"):
                spec = replace(
                    seed.tasks[0],
                    task_id="seeder",
                    key=InstanceKey("seeder." + name, seed.as_of_date),
                    initial_state=TaskState.PAUSED if name == "paused" else TaskState.INITIALIZED,
                )
                engine.submit_batch("desk." + name, replace(seed, tasks=(spec,)))
        db.execute(
            """INSERT INTO seed_runs SELECT 'copy','other',NULL,info,status,'f',NULL
            FROM seed_runs WHERE id='none'"""
        )
        snapshot = (await desk.get(QUERY)).json()
        assert snapshot["seeders"] == {
            "active": 1,
            "disabled": 2,
            "broken": 1,
            "paused": 1,
            "none": 2,
        }
        assert "continuations" not in snapshot and "parameters" not in json.dumps(snapshot)
        assert (await desk.get(QUERY, headers=desk.viewer)).json()["seeders"] is None
        db.execute("INSERT INTO template_folders VALUES('uk','','uk','uk','uk')")
        assert (await desk.get(QUERY + "&folder=uk")).json()["seeders"] == {}
        db.execute("DROP TABLE seed_publications")
        degraded = (await desk.get(QUERY)).json()
        assert degraded["config_at"] is None and degraded["seeders"] is None
        assert sum(degraded["states"].values()) == 2
        db.execute("DROP TABLE template_folders")
        assert (await desk.get(QUERY + "&folder=uk")).status_code == 503
