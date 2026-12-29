"""Check registration evidence before releasing it to the operations desk."""

import asyncio
import json
import sqlite3
from dataclasses import replace

from management_examples import open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_contracts.task_definitions import TaskState
from seedrail_management.identity.folder_access import DeskIdentity
from seedrail_management.management_command import parse_grants
from seedrail_management.monitor.grid_registrations import attach_registrations


def test_group_market_receipts():
    """Join a weekend correction without revealing commands or misattributing receipts.

    :returns: None.
    :raises AssertionError: A date, repository or permission boundary was ignored.
    """
    user = DeskIdentity(principal="London", rights=[], folders={"UK": ["task_execute"]})
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE seed_runs(id TEXT PRIMARY KEY,info TEXT,status TEXT)")
        friday, monday = "2026-02-06", "2026-02-09"
        details = dict(
            scope=["", "UK"],
            group="prices",
            day=friday,
            batch="weekend",
            runtime_source="runtime",
            official=3,
            created="2026-02-10T09:00:00+00:00",
            parameters={"region": "secret"},
            parent_execution=None,
        )
        for key, extra in [
            ("fri", {}),
            ("mon", dict(day=monday)),
            ("tue", dict(day="2026-02-10")),
            ("wed", dict(day="2026-02-11")),
            ("thu", dict(day="2026-02-12", scope=["", "US"])),
            ("asia", dict(scope=["", "JP"])),
            ("stale", dict(runtime_source="retired")),
            ("forgotten", dict(day=monday)),
            ("nav", dict(group="valuation")),
            ("rejected", {}),
            ("auto", dict(batch="", parent_execution=32)),
            ("manual", dict(batch="")),
        ]:
            db.execute(
                "INSERT INTO seed_runs VALUES(?,?,?)",
                (key, json.dumps(details | extra), "rejected" if key == "rejected" else "waiting"),
            )
        db.execute("UPDATE seed_runs SET status='unchanged' WHERE id IN ('tue','wed','thu')")
        changes = [
            dict(
                submission=key,
                day=monday if key == "desk.mon" else friday,
                task="price",
                version=1,
                restricted=False,
                activated=details["created"],
            )
            for key in (
                "desk.fri",
                "desk.mon",
                "desk.asia",
                "desk.stale",
                "desk.forgotten",
                "desk.nav",
                "desk.rejected",
                "desk.auto",
                "desk.manual",
                "import",
                "desk.lost",
            )
        ]
        result = dict(
            source="runtime",
            items=[dict(key=dict(as_of_date=d)) for d in ("2026-02-10", "2026-02-12")],
            _registrations=dict(waiting={}, changes=changes, incomplete=False),
        )
        attach_registrations(db, user, result, "prices")
        assert "_registrations" not in result and result["batches_incomplete"]
        rows = result["batches"]
        assert {row["kind"] for row in rows} == {"history", "automatic", "manual", "offline"}
        assert len(rows) == 4 and "secret" not in json.dumps(rows)
        batch = next(row for row in rows if row["kind"] == "history")
        assert [day["day"] for day in batch["days"]] == [friday, monday, "2026-02-10"]
        assert not any(s in json.dumps(rows) for s in ("desk.", "import", "weekend"))
        aliases = [day["submission"] for day in batch["days"]]
        assert len(set(aliases)) == 3
        assert [len(day["changes"]) for day in batch["days"]] == [1, 1, 0]
        assert batch["days"][2]["kept"]
        result["_registrations"] = dict(
            waiting={"desk.fri": friday, "desk.mon": monday}, changes=[], incomplete=False
        )
        attach_registrations(db, user, result, "prices")
        assert not result["batches_incomplete"]
        assert result["batches"][0]["id"] == batch["id"]
        assert [day["submission"] for day in result["batches"][0]["days"]] == aliases
        assert all(d["waiting"] and not d["changes"] for d in result["batches"][0]["days"][:2])
        result["_registrations"] = dict(waiting={}, changes=changes, incomplete=False)
        viewer = DeskIdentity(principal="Paris", rights=["task_view"])
        attach_registrations(db, viewer, result, "prices")
        assert not result.get("batches") and "_registrations" not in result
        attach_registrations(db, user, result, "")
        assert not result.get("batches")


def test_authorize_market_pages(tmp_path):
    """Keep the UK page cursor and counts independent of another desk's registrations.

    :param tmp_path: Isolated Management and Scheduler journals.
    :returns: None.
    :raises AssertionError: A hidden date affects totals, receipts or pagination.
    """

    async def compare_desks(wire, engine, host):
        """Interleave regional prices while readers page through the same group.

        :param wire: Local service credentials and loopback network.
        :param engine: Scheduler recording ordinary offline imports.
        :param host: Dedicated test Worker.
        :returns: None.
        :raises AssertionError: A hidden date changes the response.
        """
        async with open_monitor(wire) as desk:
            for number, region in ((9, "uk"), (10, "us"), (11, "uk")):
                original = make_seed(wire.root, number)
                quote = replace(original.tasks[0], depends=None, initial_state=TaskState.PAUSED)
                batch = replace(original, scope=("", region), tasks=(quote,))
                engine.submit_batch(f"private-{region}-{number}", batch)

            def grant_access(name, grant):
                """Issue independent credentials for the same template.

                :param name: Reader name.
                :param grant: Business permission and optional folder.
                :returns: Authentication headers.
                """
                token = desk.service.store.set_access(parse_grants(name, grant))
                return {"Authorization": "Bearer " + token}

            query = "grid?group=prices.A"
            auth = grant_access("london", "task_execute@uk")
            first = (await desk.get(query + "&limit=1", headers=auth)).json()
            assert first["next_page"] == {"day": "2026-02-11", "task": "valuation"}
            last = (
                await desk.get(
                    query + "&limit=1&before=2026-02-11&before_id=valuation", headers=auth
                )
            ).json()
            assert last["next_page"] is None
            assert last["items"][0]["key"]["as_of_date"] == "2026-02-09"
            for page in (first, last):
                assert page["registered_total"] == 2 and page["registered_counts"] == {"Paused": 2}
                assert len(page["batches"]) == 1
                assert page["batches"][0]["days"][0]["day"] == page["items"][0]["key"]["as_of_date"]
                assert "private-" not in json.dumps(page)
            local = (await desk.get(query, headers=grant_access("clerk", "task_view@uk"))).json()
            assert local["registered_total"] == 2 and not local["batches"]
            public = (await desk.get(query, headers=desk.viewer)).json()
            assert public["registered_total"] == 3 and not public["batches"]
            audit = (await desk.get(query, headers=grant_access("auditor", "audit"))).json()
            assert audit["registered_total"] == len(audit["batches"]) == 3
            temp = grant_access("support", "one_off_task_execute@uk")
            temporary = (await desk.get(query, headers=temp)).json()
            assert not temporary["registered_total"] and not temporary["batches"]
            config = grant_access("editor", "task_group_config_edit@uk")
            assert (await desk.get(query, headers=config)).status_code == 403

    asyncio.run(run_scenario(tmp_path, compare_desks))
