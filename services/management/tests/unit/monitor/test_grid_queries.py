"""Trace a Friday quote into the Monday portfolio without exposing sibling desks."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from management_examples import open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_contracts.rpc_messages import SeedDocument
from seedrail_contracts.rpc_transport import send_message
from seedrail_contracts.task_definitions import TaskDependency, TaskState
from seedrail_management.management_command import parse_grants
from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted


async def trace_market(wire, engine, host):
    """Keep exact cross-day evidence when replacement changes the current scope.

    :param wire: Isolated service network.
    :param engine: Scheduler with a live Worker.
    :param host: Test exchange host.
    :returns: None.
    """
    async with open_monitor(wire) as desk:
        auth = {
            "Authorization": "Bearer "
            + desk.service.store.set_access(parse_grants("portfolio", "task_execute@nav"))
        }
        fri = replace(make_seed(wire.root), scope=("", "market"))
        mon = replace(make_seed(wire.root, 9), scope=("", "nav"), task_group_id="fund.A")
        tue = replace(make_seed(wire.root, 10), scope=("", "nav"), task_group_id="fund.A")
        engine.submit_batch("mon", mon)
        offline = (await desk.get("executions/1")).json()["definition"]
        assert offline["version"] == "offline"
        assert offline["depends"]["target"]["task_instance_id"] == "quotes"
        assert (await desk.get("grid?anchor=valuation")).json()["total"] == 1
        assert "quotes" not in (await desk.get("grid?anchor=valuation", headers=auth)).text
        peer = desk.service.seed_service.delivery.peer
        import json
        from urllib.parse import urlencode

        query = urlencode(dict(access=json.dumps(dict(task_view=["nav"], read_temporary=[]))))
        projection = await send_message(
            wire.client, peer, "management/forecast?" + query, SeedDocument(mon)
        )
        assert projection.json()["items"][0]["restricted"]
        assert projection.json()["items"][0]["change"] == "unchanged"
        engine.submit_batch("fri", fri)
        key = fri.tasks[0].key
        eid = engine.tasks[key].active_id
        params = dict(task_instance_id="quotes", as_of_date="2026-02-06", stream="stdout")
        for url in [
            "instances/detail",
            f"executions/{eid}",
            f"executions/{eid}/logs?stream=stdout",
        ]:
            assert (await desk.get(url, params=params, headers=auth)).status_code == 404
        assert (await desk.get("instances", headers=auth)).json()["total"] == 1
        assert not (await desk.get("grid?anchor=valuation")).json()["truncated"]
        before = (await desk.get("grid?group=fund.A", headers=desk.viewer)).json()
        assert before["items"][0]["restricted"] and before["items"][0]["inputs"] == []
        assert not before["items"][0]["evidence_parents"]
        assert (await desk.get("grid?anchor=valuation&limit=1")).json()["truncated"]
        assert (await desk.get("grid?anchor=quotes")).json()["total"] == 2
        engine.commit_inputs(datetime.now(UTC), ExecutionStarted(eid), ExecutionFinished(eid, 0))
        engine.submit_batch("tue", tue)
        result = (await desk.get("grid?anchor=valuation&start=2026-02-09")).json()
        assert [t["key"]["task_instance_id"] for t in result["items"]] == [
            "quotes",
            "valuation",
            "valuation",
        ]
        assert result["items"][1]["inputs"][0]["input"]["execution_id"] == eid
        assert result["items"][1]["inputs"][0]["input"]["execution_number"] == 1
        assert result["items"][1]["inputs"][0]["execution_number"] == 1
        assert result["items"][1]["evidence_parents"] == [result["items"][0]["key"]]
        assert result["items"][1]["attempts"] == 1
        public = (await desk.get("grid?group=fund.A", headers=desk.viewer)).json()
        assert public["items"][0]["attempts"] is None
        assert (await desk.get("grid?anchor=valuation&end=2026-02-09")).json()["total"] == 2
        assert public["items"][0]["inputs"] == []
        assert public["items"][0]["evidence_parents"] == []
        assert public["items"][0]["restricted"]
        private = (await desk.get("grid?anchor=valuation", headers=auth)).json()
        quote, monday, _ = private["items"]
        assert quote == dict(
            key=result["items"][0]["key"],
            masked=True,
            state="Success",
            expandable=[],
            parents=[],
            candidate_parents=[],
            evidence_parents=[],
        )
        assert monday["restricted"] and not monday["inputs"]
        assert not monday["evidence_parents"] and monday["candidate_parents"] == [quote["key"]]
        assert (await desk.get("grid?anchor=quotes", headers=auth)).json()["total"] == 0
        assert "quotes" not in (await desk.get("grid?group=fund.A", headers=auth)).text
        market = desk.service.store.set_access(parse_grants("provider", "task_view@market"))
        links = (
            await desk.get("grid?anchor=quotes", headers={"Authorization": "Bearer " + market})
        ).json()["items"]
        assert len(links) == 3
        assert links[1]["masked"] and links[1]["evidence_parents"] == []
        assert "inputs" not in links[1]
        assert links[2]["masked"] and links[2]["candidate_parents"] == [quote["key"]]
        history = (
            await desk.get(
                "executions?task_instance_id=valuation&as_of_date=2026-02-09", headers=auth
            )
        ).json()
        assert history["items"][0]["definition"]["depends"] is None
        assert history["items"][0]["restricted"] and "quotes" not in str(history)
        for batch in (mon, tue):
            execution = engine.tasks[batch.tasks[0].key].active_id
            engine.commit_inputs(
                datetime.now(UTC), ExecutionStarted(execution), ExecutionFinished(execution, 0)
            )
        late = datetime.now(UTC) + timedelta(days=1)
        changed = replace(fri, scope=("", "nav"), tasks=(replace(fri.tasks[0], not_before=late),))
        changed = replace(
            changed, task_group_template_id="nav_prices", task_group_id="nav_prices.A"
        )
        engine.submit_batch("alternate-feed", changed)
        limited = (await desk.get("grid?group=fund.A", headers=auth)).json()["items"][0]
        assert limited["candidate_parents"] == [result["items"][0]["key"]]
        assert limited["restricted"] and limited["evidence_parents"] == limited["inputs"] == []
        assert "quotes" not in (await desk.get("executions/1", headers=auth)).text
        assert (
            "best_result"
            not in (await desk.get("instances/detail", params=params, headers=auth)).json()
        )
        assert (await desk.get("grid?anchor=quotes", headers=auth)).json()["items"][0][
            "offset"
        ] is None
        same = replace(
            tue.tasks[0], depends=TaskDependency(mon.tasks[0].key), initial_state=TaskState.PAUSED
        )
        engine.submit_batch("daily", replace(tue, tasks=(same,)))
        replaced = (await desk.get("grid?anchor=valuation&start=2026-02-10")).json()
        mon_cell, tue_cell = replaced["items"]
        assert tue_cell["candidate_parents"] == [mon_cell["key"]]
        assert not tue_cell["evidence_parents"]
        assert tue_cell["parents"] == [mon_cell["key"]]
        assert (await desk.get("grid?anchor=quotes")).json()["total"] == 2
        private = (await desk.get("grid?anchor=quotes", headers=auth)).json()
        assert private["total"] == 2 and private["items"][1]["restricted"]
        wire.after = lambda: desk.service.sessions.replace_grants(
            parse_grants("portfolio", "task_view@nav")
        )
        assert (await desk.get("executions/1/logs?stream=stdout", headers=auth)).status_code == 403


async def protect_queue(wire, engine, host):
    """Protect a live stop, a queued version and the public import route.

    :param wire: In-process test service.
    :param engine: Runtime with a running quote.
    :param host: Worker for the quote.
    :returns: None.
    """
    async with open_monitor(wire) as desk:
        batch = replace(make_seed(wire.root), scope=("", "market"))
        engine.submit_batch("old", batch)
        peer = desk.service.seed_service.delivery.peer
        for address, path, document in [
            (peer, "management/seeds/replay", make_seed(wire.root)),
            (wire.operator, "seeds?submission_id=spoof", batch),
            (wire.operator, "seeds?submission_id=desk.forged", make_seed(wire.root, 9)),
            (wire.operator, "seeds?submission_id=old", make_seed(wire.root)),
        ]:
            with pytest.raises(httpx.HTTPStatusError) as err:
                await send_message(wire.client, address, path, SeedDocument(document))
            assert err.value.response.status_code == 403
        engine.submit_batch("replace", replace(batch, tasks=(replace(batch.tasks[0], priority=3),)))
        with pytest.raises(httpx.HTTPStatusError) as err:
            await send_message(
                wire.client,
                peer,
                "management/seeds/third?grants=%5B%22%22%5D",
                SeedDocument(make_seed(wire.root)),
            )
        assert err.value.response.status_code == 409


def test_protect_quote_receipt(tmp_path):
    """Reject replay when two fixed folders submit the same logical quote key.

    :param tmp_path: Isolated Scheduler and Management state.
    :returns: None.
    """

    async def replace_quote(wire, engine, host):
        """Keep an earlier cancel receipt separate from the replacement desk.

        :param wire: Private HTTP channels.
        :param engine: Scheduler with the original quote.
        :param host: Registered Worker.
        :returns: None.
        """
        async with open_monitor(wire) as desk:
            original = make_seed(wire.root)
            quote = replace(original.tasks[0], initial_state=TaskState.PAUSED)
            engine.submit_batch("feed", replace(original, tasks=(quote,), scope=("", "market")))
            request = dict(
                request_id="cancel-quote",
                action="cancel",
                expected_version=0,
                key=dict(task_instance_id="quotes", as_of_date="2026-02-06"),
            )
            assert (await desk.post("operations", json=request)).json()["state"] == "Cancelled"
            alternate = replace(
                original,
                task_group_template_id="nav_prices",
                task_group_id="nav_prices.A",
                tasks=(replace(quote, priority=2),),
                scope=("", "nav"),
            )
            engine.submit_batch("alternative", alternate)
            assert (await desk.post("operations", json=request)).json()["code"] == "scope_changed"
            assert engine.tasks[quote.key].state == TaskState.PAUSED

    asyncio.run(run_scenario(tmp_path, replace_quote))


def test_trace_market(tmp_path):
    """Follow quote evidence without turning an upstream into a sibling search.

    :param tmp_path: Private service state.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, trace_market))


def test_protect_queue(tmp_path):
    """Prohibit hidden overwrites through a second delivery channel.

    :param tmp_path: Private service state.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, protect_queue))
