"""Follow one UK NAV check from a release review to an explicit version change."""

import asyncio
import base64
from pathlib import Path

import httpx
from config_examples import make_change, send_action
from management_examples import issue_header, open_monitor
from release_examples import MINUTE, OPEN, ReleaseProbe, close_times, finish_task
from rpc_scenarios import WireFaults, run_scenario
from seedrail_contracts.task_definitions import InstanceKey
from seedrail_scheduler.store.service_runtime import ServiceRuntime
from seedrail_worker.local_worker import LocalWorker

DAY = str(OPEN.date())
GROUP = "fund_nav"
SAMPLE = dict(day=DAY, parameters={"portfolio": "UK"})
CHECK = InstanceKey('fund_nav("UK").check_limits', OPEN.date())
PUBLISH = InstanceKey('fund_nav("UK").publish_nav', OPEN.date())
KEY = dict(task_instance_id=CHECK.task_instance_id, as_of_date=DAY)
NAV_KEY = dict(task_instance_id=PUBLISH.task_instance_id, as_of_date=DAY)
SOURCE = """__LCL_VERSION__: 1
task_group_template_id: "fund_nav"
identity_parameters: ["portfolio"]
parameters.portfolio.type: "str"
tasks.check_limits.argv: ["check-limits", portfolio]
tasks.check_limits.deadline: at_time(as_of_date, "18:00+00:00")
tasks.check_limits.retries: 0
tasks.publish_nav.argv: ["publish-nav", portfolio]
tasks.publish_nav.depends: tasks.check_limits(required=status.Success)
tasks.publish_nav.deadline: at_time(as_of_date, "18:00+00:00")
tasks.publish_nav.retries: 0
seeder.business_calendar: calendars.ALL_WEEKDAYS
seeder.argv: seed_next(next_seeder_date)
seeder.not_before: at_time(as_of_date, "19:00+00:00")
seeder.expected_exit_codes: [0]
"""


async def approve_change(
    desk: httpx.AsyncClient, author: dict[str, str], voter: dict[str, str], base: str
) -> str:
    """Predict the effect of exit code two before approving the exact review round.

    :param desk: Management connection to the running desk.
    :param author: Owner of the proposed template.
    :param voter: Independent approver.
    :param base: Original official source identifier.
    :returns: Newly activated source identifier.
    :raises AssertionError: The formal sample or merged version contradicts the proposed rule.
    :raises httpx.HTTPStatusError: A configuration request failed.
    """
    candidate = SOURCE + "tasks.check_limits.expected_exit_codes: [0]\n"
    branch = make_change(GROUP, branch="strict", source=candidate)
    draft = await send_action(desk, "config/save_as", branch, author)
    proposal = make_change(
        GROUP,
        **draft,
        base=base,
        activate=True,
        title="Check limits",
        samples=[SAMPLE],
        reason="Block publication when the limit check reports a discrepancy",
    )
    ref = await send_action(desk, "config/submit_review", proposal, author)
    saved = await send_action(desk, "config/review", ref, voter)
    assert saved["checks"] == "passed"
    attempt = saved["rounds"][0]["checks"][0]["attempt"]
    case = dict(ref, scenario_id=f"formal:{attempt}:0", task_id="publish_nav")
    query = dict(case, inputs=[dict(KEY, exit_code="2")])
    forecast = await send_action(desk, "config/explain_release", query, voter)
    for label, outcome, verdict in (
        ("before", "Success", "SATISFIED"),
        ("after", "Failure", "IMPOSSIBLE"),
    ):
        side = forecast[label]
        assert side["verdict"] == verdict and side["settled"]
        (publish,) = (item for item in side["tasks"] if item["key"] == NAV_KEY)
        (condition,) = publish["conditions"]
        assert condition["target"] == KEY and condition["outcome"] == outcome
    assert await send_action(desk, "config/review", ref, voter) == saved
    await send_action(desk, "config/approve", make_change(GROUP, **ref), voter)
    merge = make_change(GROUP, **ref)
    receipt = await send_action(desk, "config/merge_review", merge, author)
    assert await send_action(desk, "config/merge_review", merge, author) == receipt
    assert receipt["official"] == 2 and receipt["version"] != base
    return receipt["version"]


async def verify_evidence(
    desk: httpx.AsyncClient,
    engine: ServiceRuntime,
    checks: list[int],
    publication: int,
    base: str,
    replacement: str | None = None,
) -> int:
    """Compare the visible attempts and first dispatch evidence after each transition.

    :param desk: Operator authorized to read execution evidence.
    :param engine: Scheduler serving the original runtime.
    :param checks: Check executions in chronological order.
    :param publication: Only NAV publication execution.
    :param base: First active template identifier.
    :param replacement: Second template identifier after explicit replacement.
    :returns: Original publication dispatch frame.
    :raises AssertionError: An extra attempt, changed input, version drift or leaked slot.
    :raises httpx.HTTPStatusError: The operator cannot read the original evidence.
    """
    assert set(engine.tasks) == {CHECK, PUBLISH}
    assert set(engine.executions) == {*checks, publication}
    assert not engine.retry_successors and not engine.switching
    attempts = [checks[:2], checks[2:]] if replacement else [checks]
    assert [v.attempts for v in engine.versions[CHECK]] == attempts
    assert [v.attempts for v in engine.versions[PUBLISH]] == [[publication]]
    assert not engine.list_bindings("market")
    (worker,) = (await desk.get("workers")).raise_for_status().json()["items"]
    assert worker["available"] == worker["capacity"] == 1 and worker["reserved"] == 0
    current = (await desk.get("instances/detail", params=KEY)).raise_for_status().json()
    assert current["source"] == engine.source and current["key"] == KEY
    assert current["latest_id"] == checks[-1] and current["version"] == len(attempts) - 1
    assert current["state"] == ("Failure" if replacement else "Success")
    assert current["normal_retries"] == 0 and current["retry_at"] is None
    for index, eid in enumerate(checks):
        row = (await desk.get(f"executions/{eid}")).raise_for_status().json()
        assert row["source"] == engine.source and row["key"] == KEY
        assert row["execution_id"] == eid and row["execution_number"] == (1, 2, 1)[index]
        assert row["version"] == (0, 0, 1)[index] and row["exit_code"] == 2
        assert row["outcome"] == row["state"] == ("Failure" if index == 2 else "Success")
        spec = row["definition"]
        assert spec["version"] == (replacement if index == 2 else base)
        assert spec["retries"] == 0 and spec["expected_exit_codes"] == ([0] if index == 2 else None)
    nav = (await desk.get(f"executions/{publication}")).raise_for_status().json()
    assert nav["key"] == NAV_KEY and nav["version"] == 0 and nav["definition"]["version"] == base
    assert nav["dispatch_seq"] == 1 and nav["outcome"] == "Success"
    assert nav["source"] == engine.source and nav["execution_number"] == 1
    (used,) = nav["inputs"]
    assert used["key"] == KEY and used["task_instance_version"] == 0
    assert used["execution_id"] == checks[0] and used["state"] == "Success"
    path = f"executions/{publication}/dispatch?source={engine.source}"
    trace = (await desk.get(path)).raise_for_status().json()
    (condition,) = trace["conditions"]
    assert condition["used"] and condition["execution_id"] == checks[0]
    assert condition["state"] == "Success" and trace["frame"] > 0
    assert trace["execution_id"] == trace["latest_id"] == publication
    today = (await desk.get(path + "&mode=current")).raise_for_status().json()
    (hypothesis,) = today["conditions"]
    assert not hypothesis["used"] and hypothesis["execution_id"] == checks[-1]
    assert hypothesis["state"] == current["state"] and today["frame"] is None
    path = f"executions/{checks[0]}/logs?stream=stdout&source={engine.source}"
    log = (await desk.get(path)).raise_for_status().json()
    assert log["complete"] and log["execution_id"] == checks[0]
    assert base64.b64decode(log["data"]).decode() == f"Execution {checks[0]} returned 2"
    return trace["frame"]


async def close_portfolio(
    wire: WireFaults,
    engine: ServiceRuntime,
    host: LocalWorker,
    *,
    inspect: ReleaseProbe | None = None,
) -> None:
    """Publish NAV once, rerun the original check and opt into the new rule.

    :param wire: Private in-process transport.
    :param engine: Test Scheduler handling all three decisions.
    :param host: Worker with simulated process reports.
    :param inspect: Optional browser check between the rerun and the version change.
    :returns: None.
    :raises AssertionError: A release, receipt or retry changes the wrong execution.
    :raises httpx.HTTPStatusError: A review, registration or rerun was refused.
    """
    async with open_monitor(wire) as desk:
        voter = issue_header(desk.service.store, "risk", ["task_group_config_approval"])
        original = await send_action(
            desk, "config/import", make_change(GROUP, source=SOURCE), desk.admin
        )
        base = original["version"]
        activate = make_change(GROUP, head=base, active=True, sequence=0)
        await send_action(desk, "config/publish", activate, desk.admin)
        seed = make_change(GROUP, version=base, include=False, **SAMPLE)
        registered = await send_action(desk, "seeders/run", seed)
        assert registered["status"] == "registered"
        first = finish_task(engine, host, CHECK, 1, 2)
        published = finish_task(engine, host, PUBLISH, 2, 0)
        frame = await verify_evidence(desk, engine, [first], published, base)

        revision = engine.read_revision()
        version = await approve_change(desk, desk.admin, voter, base)
        catalog = (await desk.get("seeders")).raise_for_status().json()
        (active,) = catalog["templates"]
        assert active["version"] == version and active["published"] == 2
        (group,) = catalog["groups"]
        assert group["series"] == registered["series"] and catalog["source"] == engine.source
        assert await verify_evidence(desk, engine, [first], published, base) == frame
        assert engine.read_revision() == revision

        query = dict(key=KEY, start=DAY, end=DAY)
        preview = await send_action(desk, "cascades/preview", query)
        assert preview["roots"] == [first] and preview["source"] == engine.source
        assert {i["id"] for i in preview["items"]} == {first, published}
        change = dict(
            query,
            request_id="reopen",
            token=preview["token"],
            items=[dict(id=first, paused=False, extend=False)],
        )
        receipt = await send_action(desk, "cascades/run", change)
        assert receipt["status"] == "applied" and receipt["source"] == engine.source
        (result,) = receipt["items"]
        assert result["key"] == KEY and result["before"] == "Success"
        assert result["id"] == first and result["choice"] == "new" and result["version"] == 0
        second = finish_task(engine, host, CHECK, 4, 2)
        assert result["execution_id"] == second and result["execution_number"] == 2
        repeated = await send_action(desk, "cascades/run", change)
        assert repeated["recovery"] == receipt["recovery"]
        assert repeated["items"][0]["execution_id"] == second
        assert await verify_evidence(desk, engine, [first, second], published, base) == frame
        old = f"executions/{first}/dispatch?source={engine.source}"
        assert (await desk.get(old)).json()["latest_id"] == second
        assert (await desk.get(old + "&mode=current")).json()["code"] == "execution_changed"
        assert (
            await desk.get(f"executions/{first}/logs?stream=stdout", headers=desk.viewer)
        ).status_code == 403

        revision = engine.read_revision()
        if inspect is not None:
            await inspect(wire, desk.service, first, second)
            assert engine.read_revision() == revision
            assert await verify_evidence(desk, engine, [first, second], published, base) == frame
        history = make_change(
            GROUP,
            version=version,
            day=DAY,
            series=group["series"],
            origin=group["history"][0]["origin"],
        )
        plan = await send_action(desk, "seeders/history", history)
        assert plan["source"] == engine.source and plan["context"] == dict(
            official=2, sequence=2, origin_day=DAY, origin_official=1
        )
        rows = {row["task"]: row for row in plan["items"]}
        assert set(rows) == {CHECK.task_instance_id, PUBLISH.task_instance_id}
        assert all(
            row["decision"] == "choose" and not row["requires_worker_stop"] for row in rows.values()
        )
        check = rows[CHECK.task_instance_id]
        assert check["version"] == 0 and check["latest_execution_id"] == second
        assert check["execution_number"] == 2 and check["latest_ever_dispatched"]
        assert check["downstream"] == [PUBLISH.task_instance_id]
        assert check["before"]["expected_exit_codes"] is None
        assert check["after"]["expected_exit_codes"] == [0]
        (proposed,) = check["rule_effects"]["after"]["tasks"]
        assert proposed["examples"]["0"] == "Success" and proposed["examples"]["2"] == "Failure"
        assert rows[PUBLISH.task_instance_id]["same"] and engine.read_revision() == revision
        confirm = dict(history, confirmation=plan["confirmation"], selected=[check["key"]])
        applied = await send_action(desk, "seeders/history", confirm)
        assert applied["status"] == "registered" and applied["series"] == registered["series"]
        third = finish_task(engine, host, CHECK, 6, 2)
        final = engine.read_revision()
        assert await send_action(desk, "seeders/history", confirm) == applied
        assert engine.read_revision() == final
        engine.advance_before(OPEN + 61 * MINUTE)
        assert (
            await verify_evidence(desk, engine, [first, second, third], published, base, version)
            == frame
        )
        audit = (await desk.get("operations")).raise_for_status().json()
        assert not audit["partial"] and audit["total"] == 3
        journal = {r["request_id"]: r for r in audit["items"]}
        assert all(r["source"] == engine.source for r in journal.values())
        assert journal[seed["request_id"]]["status"] == "registered"
        assert journal[seed["request_id"]]["version"] == 1
        assert journal["reopen"]["status"] == "applied"
        (reopened,) = journal["reopen"]["items"]
        assert reopened["execution_id"] == second and reopened["state"] == "Success"
        batch = journal[history["request_id"]]
        assert batch["batch"] == applied["batch"] and batch["version"] == 2
        assert batch["status"] == "registered" and batch["days"] == [DAY]
        assert {(r["execution_id"], r["choice"], r["target"]) for r in batch["items"]} == {
            (second, "replaced", 1),
            (published, "kept", 0),
        }


def test_release_recovery(tmp_path: Path) -> None:
    """Advance one business hour without waiting for a clock or starting a business process.

    :param tmp_path: Isolated management, scheduling and log stores.
    :returns: None.
    """
    with close_times():
        asyncio.run(run_scenario(tmp_path, close_portfolio))
