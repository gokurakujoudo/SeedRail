"""Keep regional scopes and selected rows bound to the same valuation plan."""

import asyncio
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

import pytest
from rpc_scenarios import run_scenario
from seedrail_contracts.control_actions import ControlAction
from seedrail_contracts.historical_seeds import HistoricalRequest
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.seed_batches import SeedBatch
from seedrail_contracts.task_definitions import InstanceKey, TaskDependency, TaskSpec, TaskState
from seedrail_scheduler.domain.execution_records import ExecutionSuperseded, TaskControl
from seedrail_scheduler.rpc.history_registration import register_window


def test_compare_effective_priority(tmp_path):
    """Distinguish a visible override from the registered priority used for deduplication.

    :param tmp_path: Separate portfolio journals.
    :returns: None.
    :raises AssertionError: A real priority or parameter change appears identical.
    """

    async def compare_quotes(wire, engine, host):
        """Compare the new Seed against the price feed actually in use.

        :param wire: Private service transport.
        :param engine: Market Scheduler.
        :param host: Quote Worker.
        :returns: None.
        :raises AssertionError: The change indicator disagrees with the displayed comparison.
        """
        view = wire.scheduler.management
        now = datetime.now(UTC)
        key = InstanceKey("uk.quotes", date(2026, 11, 5))
        quote = TaskSpec(key, argv=("quote",), task_id="prices", initial_state=TaskState.PAUSED)
        day = SeedBatch(1, "day", key.as_of_date, "uk", "uk", "v1", (("book", "A"),), (quote,))
        engine.commit_inputs(now, day)
        changed = replace(day, parameters=(("book", "B"),))
        request = HistoricalRequest(days=(changed,), grants=("",))
        params = register_window(view, request)["items"][0]
        assert not params["same"]
        assert params["before"]["parameters"] != params["after"]["parameters"]
        engine.commit_inputs(now, TaskControl(key, ControlAction.MARK_AS_READY, priority=8000))
        plan = register_window(view, request.model_copy(update=dict(days=(day,))))
        item = plan["items"][0]
        assert item["before"]["priority"] == 8000 and item["after"]["priority"] == 3000
        assert not item["same"] and item["decision"] == "choose"
        assert engine.submit_batch("desk.repeat", day)[0]["status"] == "unchanged"
        assert engine.tasks[key].spec.priority == 8000 and len(engine.versions[key]) == 2

    asyncio.run(run_scenario(tmp_path, compare_quotes))


def test_bind_portfolio_window(tmp_path):
    """Reject a changed portfolio, private input or stale version before dispatch.

    :param tmp_path: One independent scheduler and Worker.
    :returns: None.
    :raises AssertionError: An unconfirmed effect reaches dispatch.
    """

    async def replace_quote(wire, engine, host):
        """Exercise trusted transport invariants independently of the Web form.

        :param wire: Private transport.
        :param engine: In-memory graph backed by the test journal.
        :param host: Pricing Worker.
        :returns: None.
        :raises AssertionError: An invalid preview is accepted.
        """
        view = wire.scheduler.management
        now = datetime.now(UTC)
        key = InstanceKey("fx", date(2026, 11, 5))
        original = TaskSpec(
            key, argv=("spot", "uk"), task_id="spot", not_before=now + timedelta(minutes=1)
        )
        day = SeedBatch(
            1, "desk1", key.as_of_date, "fx", "fx", "v1", (), (original,), scope=("", "uk")
        )
        engine.commit_inputs(now, day)
        proposed = replace(day, scope=("", "us"))
        window = HistoricalRequest(days=(proposed,), grants=("us",))
        for invalid in (
            window,
            window.model_copy(update=dict(days=(day, day))),
            window.model_copy(update=dict(days=(day,))),
        ):
            with pytest.raises(ProtocolError):
                register_window(view, invalid)
        window = window.model_copy(update=dict(grants=("",)))
        plan = register_window(view, window)
        assert plan["items"][0]["version"] == 0
        assert plan["items"][0]["origin_scope"] == ("", "uk")
        assert plan["items"][0]["decision"] == "choose"
        confirmed = window.model_copy(update=dict(confirmation=plan["confirmation"]))
        changed = replace(original, env=(("REGION", "US"),))
        for invalid in (
            confirmed,
            confirmed.model_copy(update=dict(selected=("unseen",))),
            confirmed.model_copy(update=dict(selected=(plan["items"][0]["key"],) * 2)),
            confirmed.model_copy(update=dict(days=(replace(proposed, tasks=(changed,)),))),
        ):
            with pytest.raises(ProtocolError):
                register_window(view, invalid)
        override = window.model_copy(update=dict(deadline=now - timedelta(minutes=1)))
        comparison = register_window(view, override)
        assert comparison["items"][0]["invalid_window"]
        with pytest.raises(ProtocolError):
            register_window(
                view,
                override.model_copy(
                    update=dict(
                        confirmation=comparison["confirmation"],
                        selected=(comparison["items"][0]["key"],),
                    )
                ),
            )
        # The waiting quote becomes eligible between the final read and admission.
        with patch("seedrail_scheduler.rpc.history_registration.datetime") as clock:
            clock.now.return_value = now + timedelta(minutes=2)
            with pytest.raises(ProtocolError) as failure:
                register_window(view, confirmed)
            assert failure.value.code == "history_changed"
        assert len(engine.versions[key]) == 1
        assert not engine.switching

    asyncio.run(run_scenario(tmp_path, replace_quote))


def test_guard_pending_reorder(tmp_path):
    """Prevent a deferred backfill from stopping work started after confirmation.

    :param tmp_path: Independent journals for a close-of-day reordering.
    :returns: None.
    :raises AssertionError: A historical replacement waits without reserving its keys.
    """

    async def change_valuation_order(wire, engine, host):
        """Reverse the feed and validation order while a price feed drains.

        :param wire: Private service transport.
        :param engine: Current Scheduler graph.
        :param host: Market Worker.
        :returns: None.
        :raises AssertionError: A mixed-graph conflict admits a stale override.
        """
        view = wire.scheduler.management
        day = date(2026, 11, 6)
        quotes = TaskSpec(InstanceKey("quotes", day), argv=("import",))
        nav = TaskSpec(
            InstanceKey("nav", day), argv=("value",), task_id="nav", initial_state=TaskState.PAUSED
        )
        checks = TaskSpec(InstanceKey("checks", day), TaskDependency(nav.key), argv=("check",))
        engine.commit_inputs(datetime.now(UTC), quotes, nav, checks)
        engine.commit_inputs(
            datetime.now(UTC),
            replace(quotes, depends=TaskDependency(checks.key)),
            replace(checks, depends=None),
        )
        assert engine.switching == {quotes.key, checks.key}
        adjusted = replace(nav, depends=TaskDependency(quotes.key))
        batch = SeedBatch(1, "desk2", day, "nav", "nav", "v2", (), (adjusted,), scope=("",))
        command = HistoricalRequest(days=(batch,), grants=("",))
        review = register_window(view, command)
        with pytest.raises(ProtocolError) as conflict:
            register_window(
                view,
                command.model_copy(
                    update=dict(
                        confirmation=review["confirmation"], selected=(review["items"][0]["key"],)
                    )
                ),
            )
        assert conflict.value.code == "version_pending"
        assert (
            not engine.has_pending_key(nav.key) and engine.tasks[nav.key].state == TaskState.PAUSED
        )

    asyncio.run(run_scenario(tmp_path, change_valuation_order))


def test_preserve_paused_dependency(tmp_path):
    """Validate a pending graph against the tasks an automatic Seed will actually keep.

    :param tmp_path: Private market journals.
    :returns: None.
    :raises AssertionError: A replacement blocks the outstanding stop confirmation.
    """

    async def reorder_quotes(wire, engine, host):
        """Hold a manual validation rule while a revised feed waits for its Worker.

        :param wire: Local Scheduler transport.
        :param engine: Market runtime.
        :param host: Pricing Worker.
        :returns: None.
        :raises AssertionError: The Scheduler admits a cycle through a retained edge.
        """
        now = datetime.now(UTC)
        day = date(2026, 11, 6)
        feed = TaskSpec(InstanceKey("quotes", day), argv=("feed",), task_id="quotes")
        nav = TaskSpec(
            InstanceKey("nav", day),
            argv=("nav",),
            task_id="nav",
            not_before=now + timedelta(hours=1),
        )
        check = TaskSpec(
            InstanceKey("review", day),
            depends=TaskDependency(nav.key),
            argv=("review",),
            task_id="review",
            initial_state=TaskState.PAUSED,
        )
        batch = SeedBatch(1, "close", day, "uk", "uk", "v1", (), (nav, check))
        engine.commit_inputs(now, feed, batch)
        execution = engine.tasks[feed.key].active_id
        engine.commit_inputs(now, replace(feed, depends=TaskDependency(check.key)))
        assert engine.switching == {feed.key}
        # Replacing both tasks would be valid, but retaining review keeps its edge to nav.
        proposed = (replace(nav, depends=TaskDependency(feed.key)), replace(check, depends=None))
        receipts = engine.submit_batch("desk.close", replace(batch, tasks=proposed))
        assert {r["status"] for r in receipts} == {"queued"}
        engine.commit_inputs(datetime.now(UTC), ExecutionSuperseded(execution))
        assert not engine.switching
        assert engine.tasks[feed.key].task_instance_version == 1
        assert engine.tasks[nav.key].spec == nav and engine.tasks[check.key].spec == check
        assert {r["status"] for r in engine.read_receipts("desk.close")} == {"rejected"}

    asyncio.run(run_scenario(tmp_path, reorder_quotes))


def test_preserve_omitted_feed(tmp_path):
    """Keep an unselected feed out of the approval while its revision is pending.

    :param tmp_path: Private registration and pricing journals.
    :returns: None.
    :raises AssertionError: An omitted feed blocks the plan or hides a retired job.
    """

    async def register_reconciliation(wire, engine, host):
        """Add a reconciliation while a Worker stops the old price feed.

        :param wire: Scheduler management endpoints.
        :param engine: Market trading session.
        :param host: Test node handling the pending feed.
        :returns: None.
        :raises AssertionError: The plan touches a job outside its scope.
        """
        day = date(2026, 11, 6)
        feed = TaskSpec(InstanceKey("quotes", day), argv=("feed",), task_id="quotes")
        retired = TaskSpec(
            InstanceKey("fax", day), argv=("fax",), task_id="fax", initial_state=TaskState.PAUSED
        )
        summary = replace(
            retired, key=InstanceKey("summary", day), task_id="summary", argv=("nav",)
        )
        batch = SeedBatch(1, "close", day, "uk", "uk", "v1", (), (feed, retired))
        engine.commit_inputs(datetime.now(UTC), batch)
        execution = engine.tasks[feed.key].active_id
        engine.commit_inputs(datetime.now(UTC), replace(feed, argv=("backup",)))
        assert engine.switching == {feed.key}
        command = HistoricalRequest(
            days=(replace(batch, seed_id="new", tasks=(summary,)),),
            grants=("",),
            omitted_names=("quotes",),
        )
        desk = wire.scheduler.management
        plan = register_window(desk, command)
        assert [(i["task"], i["decision"]) for i in plan["items"]] == [
            ("summary", "add"),
            ("fax", "keep"),
        ]
        assert plan["items"][1]["after"] is None
        register_window(desk, command.model_copy(update={"confirmation": plan["confirmation"]}))
        assert summary.key in engine.tasks and engine.switching == {feed.key}
        assert engine.tasks[feed.key].active_id == execution

    asyncio.run(run_scenario(tmp_path, register_reconciliation))
