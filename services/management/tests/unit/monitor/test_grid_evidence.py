"""Distinguish eligible quote feeds from the inputs used at dispatch."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime

from management_examples import open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    DependencyRule,
    InstanceKey,
    TaskDependency,
    TaskState,
)
from seedrail_management.management_command import parse_grants
from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted


def test_display_quote_feeds(tmp_path):
    """Show both sources while only the fallback feed releases the price selection.

    :param tmp_path: Private market and Scheduler journals.
    :returns: None.
    """

    async def select_feed(wire, engine, host):
        """Compare the same pair of feeds under ANY and EXACTLY_N.

        :param wire: Private service connections.
        :param engine: Runtime with one available slot.
        :param host: Worker that reserved the slot.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            seed = make_seed(wire.root)

            def define_task(name, depends=None):
                """Keep every pricing step on the same business day.

                :param name: Stable step identifier.
                :param depends: Required quote sources.
                :returns: One dispatchable price task.
                """
                return replace(
                    seed.tasks[0],
                    key=InstanceKey(name, seed.as_of_date),
                    task_id=name,
                    depends=depends,
                )

            primary, backup = define_task("exchange"), define_task("vendor")
            feeds = (TaskDependency(primary.key), TaskDependency(backup.key))
            choose = define_task("choose", DependencyGroup(DependencyRule.ANY, feeds))
            count = define_task("count", DependencyGroup(DependencyRule.EXACTLY_N, feeds, 1))
            engine.submit_batch("quotes", replace(seed, tasks=(primary, backup, choose, count)))
            before = (await desk.get("grid?anchor=choose")).json()["items"]
            nominee, exchange, vendor = before
            candidates = [exchange["key"], vendor["key"]]
            assert nominee["candidate_parents"] == nominee["parents"] == candidates
            assert nominee["evidence_parents"] == nominee["inputs"] == []
            for task, code in [(primary, 2), (backup, 0), (choose, 0)]:
                execution = engine.tasks[task.key].active_id
                engine.commit_inputs(
                    datetime.now(UTC),
                    ExecutionStarted(execution),
                    ExecutionFinished(execution, code),
                )
            after = (await desk.get("grid?anchor=choose")).json()["items"]
            selected = after[0]
            assert len(after) == 3
            assert selected["candidate_parents"] == selected["parents"] == candidates
            assert selected["evidence_parents"] == [vendor["key"]]
            assert selected["inputs"][0]["input"]["key"] == vendor["key"]
            published = (await desk.get("grid?group=prices.A")).json()["items"]
            assert published[0] == selected
            assert published[1]["evidence_parents"] == candidates
            assert {i["input"]["state"] for i in published[1]["inputs"]} == {"Failure", "Success"}
            downstream = (await desk.get("grid?anchor=vendor")).json()["items"]
            assert len(downstream) == 3
            assert downstream[1]["parents"] == downstream[1]["evidence_parents"] == [vendor["key"]]
            assert [i["input"]["key"] for i in downstream[1]["inputs"]] == [vendor["key"]]
            assert downstream[1]["expandable"] == []

    asyncio.run(run_scenario(tmp_path, select_feed))


def test_retain_dispatch_links(tmp_path):
    """Keep every cash ledger visible when a close has over 50 recorded inputs.

    :param tmp_path: Isolated end-of-day workflow.
    :returns: None.
    """

    async def close_books(wire, engine, host):
        """Settle closed portfolios and change the consumer's definition and scope.

        :param wire: Private Scheduler and Management connections.
        :param engine: The live trading journal.
        :param host: Settlement worker.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            seed = make_seed(wire.root)
            books = tuple(
                replace(
                    seed.tasks[0],
                    task_id=f"ledger.{i:02}",
                    key=InstanceKey(f"ledger.{i:02}", seed.as_of_date),
                    skip_when=True,
                )
                for i in range(51)
            )
            close = replace(
                seed.tasks[0],
                task_id="publish",
                key=InstanceKey("publish", seed.as_of_date),
                depends=DependencyGroup(
                    DependencyRule.ALL, tuple(TaskDependency(book.key) for book in books)
                ),
            )
            original = replace(seed, tasks=(*books, close), scope=("", "fund"))
            engine.submit_batch("settlement", original)
            execution = engine.tasks[close.key].active_id
            engine.commit_inputs(
                datetime.now(UTC), ExecutionStarted(execution), ExecutionFinished(execution, 0)
            )
            grid = (await desk.get("grid?anchor=publish")).json()
            report = grid["items"][-1]
            assert grid["total"] == 52 and report["phase"] == "history"
            assert report["more"] and len(report["inputs"]) == 50
            assert report["evidence_parents"] == [item["key"] for item in grid["items"][:-1]]
            assert report["inputs"][0]["input"]["key"]["task_instance_id"] == "ledger.01"
            revised = replace(close, depends=None, initial_state=TaskState.PAUSED)
            replacement = replace(
                seed,
                tasks=(revised,),
                scope=("", "clearing"),
                task_group_template_id="clearing",
                task_group_id="clearing.A",
            )
            engine.submit_batch("daily-adjustment", replacement)
            for rights, expected in [
                ("task_execute@clearing", 1),
                ("task_execute@clearing,task_view@fund", 1),
            ]:
                token = desk.service.store.set_access(parse_grants("dealer", rights))
                restricted = (
                    await desk.get(
                        "grid?anchor=publish", headers={"Authorization": "Bearer " + token}
                    )
                ).json()
                summary = restricted["items"][-1]
                assert restricted["total"] == expected
                assert len(summary["evidence_parents"]) == expected - 1
                assert summary["inputs"] == [] and not summary["more"]
                assert not summary["candidate_parents"] and summary["phase"] == "future"

    asyncio.run(run_scenario(tmp_path, close_books))
