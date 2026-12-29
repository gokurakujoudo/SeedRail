"""Share a single confirmation between two pricing tabs."""

import asyncio

from management_examples import open_monitor
from rpc_scenarios import run_scenario


async def exercise_confirmation(wire, engine, host):
    """Check owner isolation, duplicate requests and a replaced journal.

    :param wire: Local HTTP services.
    :param engine: Pricing Scheduler.
    :param host: One-slot Worker.
    :returns: None.
    """
    async with open_monitor(wire) as desk:
        body = dict(
            as_of_date="2026-02-06",
            argv=["holdings.exe", "secret-arg"],
            initial_state="Paused",
            expected_exit_codes=[2, 0, 2],
            depends=dict(task_instance_id="prices", as_of_date="2026-02-06", required="Success"),
            env={"SECRET": "private-env"},
        )
        preview = (await desk.post("temporary-tasks/preview", json=body)).json()
        path = "temporary-tasks/previews/" + preview["preview_id"]
        assert (await desk.get(path, headers=desk.other)).status_code == 403
        draft = await desk.get(path)
        assert "secret-arg" in draft.text and "private-env" not in draft.text
        assert draft.json()["status"] == "preview"
        rules = draft.json()["rule_effects"]
        assert rules == preview["rule_effects"] and rules["available"]
        (effect,) = rules["tasks"]
        assert effect["allowed"] == ["0", "2"] and effect["initial_state"] == "Paused"
        assert effect["conditions"][0]["accepts"] == ["Success"]
        assert "secret-arg" not in str(rules) and "private-env" not in str(rules)
        left, right = await asyncio.gather(
            desk.post(path + "/confirm", json={}), desk.post(path + "/confirm", json={})
        )
        assert left.json()["request_id"] == right.json()["request_id"]
        done = await desk.get(path)
        assert done.json()["execution_id"] == 1 and done.json()["status"] == "accepted"
        assert "secret-arg" not in done.text and "rule_effects" not in done.json()
        assert (await desk.post(path + "/confirm", json={})).json()["execution_id"] == 1
        assert len(engine.tasks) == len(engine.executions) == 1
        records = await desk.get("operations")
        assert "secret-arg" not in records.text and "private-env" not in records.text
        assert len(records.json()["items"]) == 1
        assert not (await desk.get("operations", headers=desk.other)).json()["items"]
        cancel = dict(
            action="cancel",
            key=done.json()["key"],
            expected_version=0,
            expected_source="obsolete",
            request_id="stale",
        )
        assert (await desk.post("operations", json=cancel)).json()["code"] == "runtime_changed"
        assert engine.executions[1].state == "Paused"


def test_preview_tabs(tmp_path):
    """Preserve the first registration across concurrent confirmations.

    :param tmp_path: Isolated ledgers.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_confirmation))


async def exercise_receipts(wire, engine, host):
    """Lose the response to a paused check and reopen its preview.

    :param wire: Network with a response loss after Scheduler commit.
    :param engine: Original Scheduler ledger.
    :param host: Worker reserved for later release.
    :returns: None.
    """
    async with open_monitor(wire) as desk:
        body = dict(
            as_of_date="2026-02-09",
            argv=["balances.exe", "sensitive-portfolio"],
            initial_state="Paused",
        )
        saved = (await desk.post("temporary-tasks/preview", json=body)).json()
        path = "temporary-tasks/previews/" + saved["preview_id"]
        wire.drop.add("/v1/management/commands")
        first = (await desk.post(path + "/confirm", json={})).json()
        assert first["status"] == "pending_lookup"
        pending = await desk.get(path)
        assert "sensitive-portfolio" not in pending.text
        assert pending.json()["request_id"] == first["request_id"]
        revision = engine.read_revision()
        receipt = "operations/" + first["request_id"]
        assert (await desk.get(receipt)).json()["execution_id"] == 1
        assert (await desk.post(receipt + "/reconfirm", json={})).json()["execution_id"] == 1
        assert (await desk.get(path)).json()["status"] == "accepted"
        assert engine.read_revision() == revision and len(engine.executions) == 1
        assert "sensitive-portfolio" not in (await desk.get("audit", headers=desk.admin)).text


def test_restore_preview(tmp_path):
    """Read the original decision without creating a second holdings task.

    :param tmp_path: Isolated service data.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_receipts))
