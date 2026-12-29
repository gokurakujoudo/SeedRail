"""Verify single-day task selection against the published NAV template and runtime index."""

import asyncio
from datetime import UTC, date, datetime
from pathlib import Path

from config_examples import make_change, send_action
from management_examples import open_monitor
from rpc_scenarios import run_scenario
from scenarios.template_scenario import PRICING
from seedrail_contracts.seed_batches import SeedBatch
from seedrail_contracts.seed_graph import SeedGraph
from seedrail_contracts.task_definitions import InstanceKey, TaskDependency, TaskSpec
from seedrail_management.config import preview_runner
from seedrail_management.management_command import parse_grants
from unit.config.test_preview_runner import expire_process

NAV = Path(__file__).parents[2].joinpath("scenarios/fund_nav.lclcfg").read_text(encoding="utf-8")


async def publish_template(desk, name, source, folder=""):
    """Activate a test-owned template with its default version.

    :param desk: Authenticated Management client.
    :param name: Permanent template identifier.
    :param source: Independent test scenario.
    :param folder: Target template folder.
    :returns: Active selector.
    """
    request = make_change(name, source=source, folder_id=folder)
    main = await send_action(desk, "config/import", request, desk.admin)
    activate = make_change(name, head=main["version"], active=True, sequence=0)
    await send_action(desk, "config/publish", activate, desk.admin)
    return dict(template=name, version=main["version"])


def test_open_nav_replay(tmp_path, monkeypatch):
    """Read the ten published choices even if the preview interpreter cannot start.

    :param tmp_path: Isolated runtime stores.
    :param monkeypatch: Force the interpreter time limit during form opening.
    :returns: None.
    """

    async def open_form(wire, engine, host):
        """Open a locked rerun without evaluating the saved inputs again.

        :param wire: Local service transport.
        :param engine: Empty Scheduler.
        :param host: Isolated Worker.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            version = await publish_template(desk, "fund_nav", NAV)
            with monkeypatch.context() as patch:
                patch.setattr(preview_runner, "invoke_interpreter", expire_process)
                request = dict(version, names_only=True)
                form = await desk.get("seeders/fields", params=request, headers=desk.other)
                assert form.json() == {
                    "enabled": True,
                    "task_names": [
                        "carry_nav",
                        "custody_positions",
                        "shadow_positions",
                        "universe",
                        "cash_ledger",
                        "mark_positions",
                        "calculate_nav",
                        "check_limits",
                        "publish_nav",
                        "seeder",
                    ],
                }
                denied = await desk.get("seeders/fields", params=request, headers=desk.viewer)
                assert denied.status_code == 403
            assert not engine.tasks

    asyncio.run(run_scenario(tmp_path, open_form))


def test_preview_nav_graph(tmp_path):
    """Join next-day consumers to a proposed NAV date without walking their dependencies.

    :param tmp_path: Private finance desk and Scheduler.
    :returns: None.
    """

    async def check_graph(wire, engine, host):
        """Offer a same-group continuation, an external date and a cross-book consumer.

        :param wire: Authenticated runtime transport.
        :param engine: Isolated Scheduler.
        :param host: Idle Worker.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            folder = await send_action(
                desk, "config/create_folder", make_change(name="NAV", parent_id=""), desk.admin
            )
            version = await publish_template(desk, "fund_nav", NAV, folder["folder_id"])
            body = make_change(**version, day="2026-12-21", expressions={"portfolio": '"UK"'})
            mismatch = await desk.post("seeders/graph", json=dict(body, version="bad"))
            assert mismatch.json()["code"] == "inactive_group"
            assert (
                await desk.post("seeders/graph", json=body, headers=desk.viewer)
            ).status_code == 403
            day = date(2026, 12, 21)
            later = date(2026, 12, 22)
            nav = InstanceKey('fund_nav("UK").publish_nav', day)
            direct = TaskSpec(
                InstanceKey("risk().exposure", later),
                TaskDependency(nav),
                argv=("risk",),
                task_id="exposure",
            )
            hidden = TaskSpec(
                InstanceKey("risk().report", later),
                TaskDependency(direct.key),
                argv=("report",),
                task_id="report",
            )
            batch = SeedBatch(1, "morning", later, "risk", "risk()", "v1", (), (direct, hidden))
            engine.commit_inputs(datetime.now(UTC), batch)
            revision = engine.read_revision()
            report = await send_action(desk, "seeders/graph", body, desk.other)
            assert report["incomplete"] == [] and not report["restricted"]
            assert "parameters" not in str(report) and "argv" not in str(report)
            rows = {row["name"]: row for row in report["items"] if row["name"]}
            assert len(rows) == 10
            assert rows["seeder"]["parents"] == [rows["publish_nav"]["key"]]
            assert rows["carry_nav"]["parents"] == [
                dict(task_instance_id=nav.task_instance_id, as_of_date="2026-12-18")
            ]
            assert len(rows["universe"]["parents"]) == 3
            external = {
                row["key"]["task_instance_id"]: row for row in report["items"] if not row["name"]
            }
            assert set(external) == {
                nav.task_instance_id,
                'market_close("UK").publish_prices',
                'market_close("UK").validate_prices',
                'market_close("UK").fx_fix',
                direct.key.task_instance_id,
            }
            assert external["risk().exposure"]["parents"] == [rows["publish_nav"]["key"]]
            assert external["risk().exposure"]["version"] == 0
            assert external[nav.task_instance_id]["version"] is None
            assert not external[nav.task_instance_id]["parents"]
            assert engine.read_revision() == revision and set(engine.tasks) == {
                direct.key,
                hidden.key,
            }
            assert desk.service.db.execute("SELECT count(*) FROM seed_runs").fetchone()[0] == 0
            limited = SeedGraph(
                group='fund_nav("UK")',
                day=day,
                parents={"publish_nav": (direct.key,), "seeder": (nav,)},
                grants=("other",),
            )
            filtered = await wire.scheduler.management.inspect_graph(limited)
            assert filtered["restricted"] and len(filtered["items"]) == 2
            assert filtered["items"][1]["parents"] == [nav]
            assert "risk()" not in str(filtered)

            # The NAV operator can see the risk desk's task names but cannot run them.
            access = "task_execute@" + folder["folder_id"]
            for grants, allowed in ((access, []), (access + ",task_view", ["risk().exposure"])):
                token = desk.service.store.set_access(parse_grants("nav-ops", grants))
                operator = {"Authorization": "Bearer " + token}
                graph = await send_action(desk, "seeders/graph", body, operator)
                consumers = [
                    r["key"]["task_instance_id"]
                    for r in graph["items"]
                    if rows["publish_nav"]["key"] in r["parents"] and not r["name"]
                ]
                assert consumers == allowed
                preview = dict(body, task_names=["publish_nav"], include=False)
                check = await send_action(desk, "seeders/history", preview, operator)
                assert len(check["items"]) == 1
                assert check["items"][0]["downstream"] == allowed
                assert "risk().report" not in str(check)
            assert engine.read_revision() == revision

    asyncio.run(run_scenario(tmp_path, check_graph))


def test_check_graph_sources(tmp_path, monkeypatch):
    """Discard failed and stale observations instead of displaying a graph under new inputs.

    :param tmp_path: Private ledger.
    :param monkeypatch: Simulate a publication change during a read.
    :returns: None.
    """

    async def check_sources(wire, engine, host):
        """Read the parameter form twice and guard the graph against a concurrent activation.

        :param wire: Runtime and transport failure controls.
        :param engine: Scheduler with no tasks.
        :param host: Idle Worker.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            version = await publish_template(desk, "pricing", PRICING)
            request = make_change(**version, day="2026-12-21", parameters={"portfolio": "UK"})
            failed = await desk.post(
                "seeders/graph", json=dict(request, expressions={"source": "oops"})
            )
            assert failed.json()["code"] == "invalid_expression"
            wire.drop.add("/v1/management/seed-graph")
            assert (await desk.post("seeders/graph", json=request)).json()[
                "code"
            ] == "scheduler_unavailable"
            db = desk.service.db

            def switch_version():
                """Record a new activation of the same snapshot.

                :returns: None.
                """
                with db:
                    db.execute("UPDATE publication_revision SET sequence=sequence+1")

            wire.after = switch_version
            assert (await desk.post("seeders/graph", json=request)).json()["code"] == "main_changed"
            fields = await desk.get("seeders/fields", params=version)
            assert fields.json()["parameters"]["source"]["default"] == "exchange"
            with monkeypatch.context() as patch:
                patch.setattr(preview_runner, "invoke_interpreter", expire_process)
                cached = await desk.get("seeders/fields", params=version)
                assert cached.json() == fields.json()
                config = desk.service.config_service
                verify = config.verify_user

                def verify_then_switch(*args):
                    """Change activation after the original identity check.

                    :param args: Request and authenticated user.
                    :returns: None.
                    """
                    verify(*args)
                    switch_version()

                patch.setattr(config, "verify_user", verify_then_switch)
                assert (await desk.get("seeders/fields", params=version)).json()[
                    "code"
                ] == "main_changed"
            assert not engine.tasks

    asyncio.run(run_scenario(tmp_path, check_sources))
