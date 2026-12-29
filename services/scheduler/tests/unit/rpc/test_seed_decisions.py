"""Review stale market-data definitions before replacing reserved jobs."""

import asyncio
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from rpc_scenarios import run_scenario
from seedrail_contracts.cascade_requests import CascadeBatch, RecoveryItem
from seedrail_contracts.control_actions import ControlAction
from seedrail_contracts.historical_seeds import HistoricalRequest
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.seed_batches import SeedBatch
from seedrail_contracts.task_definitions import InstanceKey, TaskDependency, TaskSpec, TaskState
from seedrail_scheduler.domain.execution_records import (
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
    WorkerUpdate,
)
from seedrail_scheduler.rpc.history_registration import register_window


def test_review_market_revision(tmp_path):
    """Distinguish a routine price revision from a trader's earlier decisions.

    :param tmp_path: Temporary desk journals.
    :returns: None.
    :raises AssertionError: A revised feed overwrites a protected run.
    """

    async def replace_feed(wire, engine, host):
        """Keep a paused feed and an obsolete audit job without losing either history.

        :param wire: Local service transport.
        :param engine: Market scheduler.
        :param host: Test Worker.
        :returns: None.
        :raises AssertionError: Replacing a waiting job ignores a protection.
        """
        view = wire.scheduler.management
        now = datetime.now(UTC)
        day = date(2026, 11, 5)

        def quote_task(name, **kwargs):
            """Price one asset class with today's venue.

            :param name: Asset class or reporting task.
            :param kwargs: Extra scheduling options.
            :returns: Frozen price definition.
            :raises ValueError: Invalid task options.
            """
            return TaskSpec(
                InstanceKey(name, day),
                argv=("quote", "uk"),
                task_id=name,
                not_before=now + timedelta(hours=1),
                **kwargs,
            )

        old = (
            quote_task("fx"),
            quote_task("bond"),
            quote_task("debt"),
            quote_task("equity", initial_state=TaskState.PAUSED),
            quote_task("rates", skip_when=True),
            quote_task("obsolete"),
        )
        original = SeedBatch(1, "old", day, "fx", "fx", "v1", (), old, scope=("", "uk"))
        engine.commit_inputs(now, original)
        engine.commit_inputs(now, TaskControl(old[2].key, ControlAction.PAUSE))
        engine.commit_inputs(now, TaskControl(old[2].key, ControlAction.RESUME))
        updated = replace(old[0], argv=("quote", "uk2"))
        batch = replace(original, seed_id="new", tasks=(updated, *old[1:5], quote_task("gold")))
        window = HistoricalRequest(days=(batch,), grants=("uk",))
        plan = register_window(view, window)
        rows = {i["task"]: i for i in plan["items"]}
        assert {name: i["decision"] for name, i in rows.items()} == {
            "fx": "replace",
            "bond": "keep",
            "debt": "choose",
            "equity": "choose",
            "rates": "choose",
            "gold": "add",
            "obsolete": "keep",
        }
        assert rows["rates"]["outcome"] == "Skipped"
        assert rows["obsolete"]["after"] is None
        assert rows["obsolete"]["requires_worker_stop"] is False
        assert rows["gold"]["latest_ever_dispatched"] is None
        assert rows["gold"]["current_priority"] is None
        early = window.model_copy(update=dict(deadline=now + timedelta(minutes=15)))
        blocked = register_window(view, early)
        bond = next(r for r in blocked["items"] if r["task"] == "bond")
        assert bond["invalid_window"] and bond["decision"] == "replace"
        confirm = window.model_copy(update=dict(confirmation=plan["confirmation"]))
        with pytest.raises(ProtocolError, match="invalid_selection"):
            register_window(view, confirm.model_copy(update=dict(selected=(rows["bond"]["key"],))))
        register_window(view, confirm.model_copy(update=dict(selected=(rows["rates"]["key"],))))
        assert engine.tasks[old[0].key].task_instance_version == 1
        assert engine.tasks[old[4].key].task_instance_version == 1
        assert engine.tasks[old[2].key].task_instance_version == 0
        report = register_window(view, window.model_copy(update=dict(days=(original,))))
        assert next(i for i in report["items"] if i["task"] == "fx")["decision"] == "replace"

    asyncio.run(run_scenario(tmp_path, replace_feed))


def test_keep_settled_and_pending_feeds(tmp_path):
    """Keep a result, pending retry and released dispatch while adding new daily business.

    :param tmp_path: Isolated quote desk journals.
    :returns: None.
    :raises AssertionError: Automatic seeding reopens a protected market feed.
    """

    async def roll_market(wire, engine, host):
        """Preserve the first market execution through an automatic continuation.

        :param wire: Local service transport.
        :param engine: Registered Scheduler.
        :param host: Market Worker.
        :returns: None.
        :raises AssertionError: A protected quote is lost or overwritten.
        """
        view = wire.scheduler.management
        now = datetime.now(UTC)
        day = date(2026, 12, 7)
        specs = tuple(
            TaskSpec(InstanceKey(name, day), argv=("price", name), task_id=name)
            for name in ("fx", "index", "rate", "holiday", "equity", "etf")
        )
        fx, index, rate, holiday, equity, etf = specs
        original = SeedBatch(
            1,
            "opening",
            day,
            "market",
            "market",
            "v1",
            (),
            (
                fx,
                replace(
                    index, retries=1, retry_delay=timedelta(minutes=30), expected_exit_codes=[0]
                ),
                rate,
                replace(holiday, skip_when=True),
                replace(equity, not_before=now + timedelta(hours=1)),
            ),
        )
        engine.commit_inputs(now, original)
        for source in (fx, index):
            eid = engine.tasks[source.key].active_id
            engine.commit_inputs(
                now, ExecutionStarted(eid), ExecutionFinished(eid, 0 if source is fx else 2)
            )
        old = engine.executions[engine.tasks[rate.key].active_id]
        engine.commit_inputs(
            now,
            replace(engine.workers["market"], online=False),
            WorkerUpdate(old.execution_id, "market", old.dispatch_seq, None),
        )
        assert engine.executions[old.execution_id].dispatched_at is None
        assert engine.tasks[fx.key].state == TaskState.SUCCESS
        assert len(engine.tasks[index.key].attempts) == 2
        updated = replace(
            original,
            seed_id="midday",
            tasks=tuple(
                replace(s, argv=("reprice", s.task_id), not_before=now + timedelta(hours=2))
                for s in specs
            ),
        )
        actions = engine.submit_batch("desk.midday", updated)
        rows = {r["key"]["task_instance_id"]: r for r in actions}
        for s in (fx, index, rate, holiday):
            assert rows[s.task_id]["status"] == "unchanged"
            assert rows[s.task_id]["reason"]
            assert engine.tasks[s.key].task_instance_version == 0
        assert rows["equity"]["status"] == "replaced" and rows["etf"]["status"] == "added"
        preview = HistoricalRequest(days=(replace(updated, seed_id="operator"),), grants=("",))
        report = register_window(view, preview)
        by_name = {row["task"]: row for row in report["items"]}
        assert by_name["fx"]["latest_execution_id"] == engine.tasks[fx.key].attempts[0]
        assert by_name["fx"]["outcome"] == "Success" and by_name["fx"]["execution"] is None
        assert by_name["fx"]["latest_ever_dispatched"] is True
        assert by_name["fx"]["requires_worker_stop"] is False
        assert by_name["index"]["execution_number"] == 2
        assert by_name["index"]["latest_ever_dispatched"] is False
        assert by_name["index"]["requires_worker_stop"] is False
        assert by_name["rate"]["latest_ever_dispatched"] is True
        assert by_name["rate"]["requires_worker_stop"] is False
        assert by_name["rate"]["decision"] == "choose"
        assert by_name["etf"]["decision"] == "keep"
        confirm = preview.model_copy(
            update=dict(confirmation=report["confirmation"], selected=(by_name["holiday"]["key"],))
        )
        register_window(view, confirm)
        resumed = register_window(view, preview)
        assert next(r for r in resumed["items"] if r["task"] == "holiday")["decision"] == "choose"

    asyncio.run(run_scenario(tmp_path, roll_market))


def test_replace_market_order(tmp_path):
    """Validate the confirmed group as a whole when a paused task changes its inputs.

    :param tmp_path: Isolated quote journals.
    :returns: None.
    :raises AssertionError: An intermediate dependency graph rejects a valid revision.
    """

    async def reverse_sources(wire, engine, host):
        """Move the primary source behind the secondary without activating a temporary cycle.

        :param wire: Local service transport.
        :param engine: Registered Scheduler.
        :param host: Test Worker.
        :returns: None.
        :raises AssertionError: Confirmed definitions failed to activate together.
        """
        view = wire.scheduler.management
        now = datetime.now(UTC)
        day = date(2026, 12, 8)
        fx = TaskSpec(
            InstanceKey("prices", day),
            argv=("price",),
            task_id="prices",
            not_before=now + timedelta(hours=1),
        )
        alt = TaskSpec(
            InstanceKey("backup", day),
            TaskDependency(fx.key),
            argv=("alt",),
            task_id="backup",
            initial_state=TaskState.PAUSED,
        )
        first = SeedBatch(1, "before", day, "uk", "uk", "v1", (), (fx, alt))
        engine.commit_inputs(now, first)
        batch = replace(
            first,
            seed_id="after",
            submission_id="desk.after",
            tasks=(replace(fx, depends=TaskDependency(alt.key)), replace(alt, depends=None)),
        )
        window = HistoricalRequest(days=(batch,), grants=("",))
        plan = register_window(view, window)
        confirm = window.model_copy(update=dict(confirmation=plan["confirmation"]))
        with pytest.raises(ValueError):
            register_window(view, confirm)
        key = next(r["key"] for r in plan["items"] if r["task"] == "backup")
        register_window(view, confirm.model_copy(update=dict(selected=(key,))))
        assert engine.tasks[fx.key].task_instance_version == 1
        assert engine.tasks[alt.key].task_instance_version == 1
        assert engine.tasks[alt.key].state == TaskState.PAUSED

    asyncio.run(run_scenario(tmp_path, reverse_sources))


def test_hold_market_recovery(tmp_path):
    """Reject competing historical updates while a recovery is waiting for the Worker.

    :param tmp_path: Isolated market journals.
    :returns: None.
    :raises AssertionError: A recovery reservation remains open to a replacement.
    """

    async def guard_repair(wire, engine, host):
        """Hold the price feed until its interruption is confirmed.

        :param wire: Local service transport.
        :param engine: Registered Scheduler.
        :param host: Test Worker.
        :returns: None.
        :raises AssertionError: The desk can stage an update behind a pending correction.
        """
        now = datetime.now(UTC)
        day = date(2026, 12, 8)
        fx = TaskSpec(InstanceKey("prices", day), argv=("price",), task_id="prices")
        first = SeedBatch(1, "before", day, "uk", "uk", "v1", (), (fx,))
        engine.commit_inputs(now, first)
        eid = engine.tasks[fx.key].active_id
        engine.commit_inputs(now, ExecutionStarted(eid))
        item = RecoveryItem(eid, TaskState.RUNNING, False, None)
        engine.commit_inputs(now, CascadeBatch("alice", "recover", "approved", (item,)))
        assert fx.key in engine.switching
        window = HistoricalRequest(days=(replace(first, seed_id="after"),), grants=("",))
        with pytest.raises(ProtocolError, match="version_pending"):
            register_window(wire.scheduler.management, window)

    asyncio.run(run_scenario(tmp_path, guard_repair))
