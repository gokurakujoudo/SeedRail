"""Terminate Management at the boundary of a frozen review merge."""

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest
from config_examples import open_market, send_action
from management_examples import open_monitor
from rpc_scenarios import run_scenario

CRASH = """
import asyncio, json, os,sys
from pathlib import Path
sys.path[:0]=sys.argv[1:3]
from config_examples import make_change,open_market,send_action
from review_examples import grant_reviewer,propose_prices

async def merge_prices():
    async with open_market(Path.cwd()) as desk:
        draft, ref = await propose_prices(desk)
        await send_action(desk,"approve",make_change(**ref),grant_reviewer(desk))
        request = make_change(**ref)
        Path("attempt.json").write_text(json.dumps([draft,request]))
        if sys.argv[3]=="before":
            db = desk.store.db
            db.create_function("cut_power",0,lambda:os._exit(83))
            db.execute("CREATE TEMP TRIGGER fail_merge AFTER INSERT ON template_receipts BEGIN SELECT cut_power(); END")
        async def interrupt_response(response):
            if response.status_code == 200:
                os._exit(84)
        desk.event_hooks["response"].append(interrupt_response)
        await send_action(desk,"merge_review",request,desk.admin)
asyncio.run(merge_prices())
"""


@pytest.mark.parametrize("boundary", ["before", "after"])
def test_recover_merge(tmp_path, boundary):
    """Look up the receipt before acting on a commit whose HTTP response was lost.

    :param tmp_path: Isolated configuration library.
    :param boundary: Before commit or before reading the successful response.
    :returns: None.
    """
    child = subprocess.run(
        [
            sys.executable,
            "-IB",
            "-c",
            CRASH,
            str(Path("src").absolute()),
            str(Path("tests").absolute()),
            boundary,
        ],
        cwd=tmp_path,
        timeout=60,
    )
    committed = boundary == "after"
    assert child.returncode == (84 if committed else 83)
    draft, request = json.loads((tmp_path / "attempt.json").read_text())

    async def inspect_merge():
        """Confirm the entire approval, branch and activation transaction.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            db = desk.store.db
            result = await desk.post(
                "receipt", json={"request_id": request["request_id"]}, headers=desk.admin
            )
            rows = db.execute(
                "SELECT version FROM template_versions WHERE official IS NOT NULL ORDER BY official"
            ).fetchall()
            assert rows[0][0] == draft["base"] and len(rows) == (2 if committed else 1)
            assert db.execute(
                "SELECT count(*) FROM template_versions WHERE official IS NULL"
            ).fetchone()[0] == int(not committed)
            assert db.execute(
                "SELECT count(*) FROM audit_events WHERE operation='config_merge_review' AND request_id=?",
                (request["request_id"],),
            ).fetchone()[0] == int(committed)
            assert (
                db.execute(
                    "SELECT count(*) FROM review_events WHERE action='approve' AND revision=1"
                ).fetchone()[0]
                == 1
            )
            if not committed:
                assert result.status_code == 404
                assert db.execute("SELECT state FROM config_reviews").fetchone()[0] == "open"
                assert not db.execute("SELECT 1 FROM seed_publications").fetchone()
                return
            receipt = result.raise_for_status().json()
            assert receipt["official"] == 2 and receipt["revision"] == 1
            assert rows[1][0] == receipt["version"]
            assert (
                db.execute("SELECT version FROM seed_publications").fetchone()[0]
                == receipt["version"]
            )
            assert await send_action(desk, "merge_review", request, desk.admin) == receipt
            assert db.execute("SELECT count(*) FROM template_versions").fetchone()[0] == 2
            assert (
                db.execute(
                    "SELECT count(*) FROM review_events WHERE action='merge_review'"
                ).fetchone()[0]
                == 1
            )

    asyncio.run(inspect_merge())


SELECT = """
import asyncio, json, os, sys
from pathlib import Path
sys.path[:0]=[str(Path.cwd()/"src"),str(Path.cwd()/"tests")]
from config_examples import send_action
from management_examples import open_monitor
from rpc_scenarios import run_scenario
from unit.seeding.test_seed_service import open_prices

async def select_quotes(wire,engine,host):
    async with open_monitor(wire) as desk:
        publication,first=await open_prices(desk)
        await send_action(desk,"config/publish",publication,desk.admin)
        choice=dict(first,task_names=["prices"],include=False)
        plan=await send_action(desk,"seeders/history",choice,desk.admin)
        assert plan["days"][0]["omitted"]==["seeder"]
        confirmed=dict(choice,confirmation=plan["confirmation"])
        (wire.root/"selection.json").write_text(json.dumps(confirmed))
        async def drop_receipt(response):
            if engine.tasks and response.status_code==200:
                os._exit(85)
        wire.client.event_hooks["response"].append(drop_receipt)
        await send_action(desk,"seeders/history",confirmed,desk.admin)
asyncio.run(run_scenario(Path(sys.argv[1]),select_quotes))
"""


def test_recover_selection(tmp_path):
    """Recover the original selected quotes without registering the omitted Seeder.

    :param tmp_path: Private host data, reused after losing the confirmation.
    :returns: None.
    """
    child = subprocess.run([sys.executable, "-IB", "-c", SELECT, str(tmp_path)], timeout=90)
    assert child.returncode == 85
    confirmed = json.loads((tmp_path / "selection.json").read_text())

    async def inspect_selection(wire, engine, host):
        """Read the durable submission and replay exactly the same request.

        :param wire: Reopened service endpoints.
        :param engine: Original Scheduler journal.
        :param host: Independently recovered Worker.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            rows = (await desk.get("seeders")).json()["groups"][0]["history"]
            assert len(rows) == 1 and rows[0]["status"] == "registered"
            receipt = await send_action(desk, "seeders/history", confirmed, desk.admin)
            assert receipt["status"] == "registered"
            assert [key.task_instance_id for key in engine.tasks] == ['pricing("UK").prices']
            assert (
                list(engine.executions) == [1] and engine.executions[1].task_instance_version == 0
            )
            assert engine._db.execute("SELECT count(*) FROM submissions").fetchone() == (1,)

    asyncio.run(run_scenario(tmp_path, inspect_selection))
