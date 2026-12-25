"""Check replacement of live pricing definitions and their launch windows."""

from dataclasses import replace

from scenarios.pricing_scenario import (
    ALERT,
    EXCHANGE,
    FRIDAY,
    LOCAL_WORKER,
    MINUTE,
    OPEN_TIME,
    SNAPSHOT,
    VENDOR,
    send_events,
)
from seedrail_contracts.historical_seeds import HistoricalWindow
from seedrail_contracts.seed_batches import ImportStatus, SeedBatch, encode_batch
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    DependencyRule,
    TaskDependency,
    TaskSpec,
    TaskState,
)
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    DependencyVerdict,
    ExecutionFinished,
    ExecutionStarted,
    ExecutionSuperseded,
    TaskControl,
)
from seedrail_scheduler.runtime.scheduler_core import StepScheduler


def test_protect_each_reserved_business_date():
    """Protect a new date while a prior price correction drains its Worker.

    :returns: None.
    :raises AssertionError: Pending or queued replacements inherit a different date's scope.
    """
    scheduler = StepScheduler()
    friday = replace(EXCHANGE, as_of_date=FRIDAY)
    provider = TaskSpec(friday, task_id="prices", argv=("prices", "emea"))
    original = SeedBatch(
        1,
        "friday",
        FRIDAY,
        "pricing",
        "prices",
        "prices.lclcfg",
        (),
        (provider,),
        scope=("", "emea"),
    )
    monday = replace(
        original,
        seed_id="monday",
        as_of_date=EXCHANGE.as_of_date,
        scope=("", "london"),
        tasks=(replace(provider, key=EXCHANGE),),
    )
    send_events(scheduler, OPEN_TIME, LOCAL_WORKER, original)
    correction = replace(original, tasks=(replace(provider, argv=("prices", "revised")),))
    pending = send_events(scheduler, OPEN_TIME, HistoricalWindow((correction, monday)))
    assert pending.stop_requests == [1] and EXCHANGE not in scheduler.tasks
    assert scheduler.conflicts_with_scope(EXCHANGE, original.scope)
    assert not scheduler.conflicts_with_scope(EXCHANGE, monday.scope)
    assert not scheduler.conflicts_with_scope(friday, original.scope)

    fallback = replace(monday, tasks=(replace(provider, key=VENDOR),))
    queued = send_events(scheduler, OPEN_TIME, HistoricalWindow((original, fallback)))
    assert all(item.status == ImportStatus.QUEUED for item in queued.receipts)
    assert scheduler.conflicts_with_scope(VENDOR, original.scope)
    assert not scheduler.conflicts_with_scope(VENDOR, monday.scope)
    send_events(scheduler, OPEN_TIME + MINUTE, ExecutionSuperseded(1))
    assert scheduler.tasks[EXCHANGE].source == monday
    assert scheduler.tasks[VENDOR].source == fallback
    assert not scheduler.conflicts_with_scope(VENDOR, original.scope)


def test_release_unchanged_rollover():
    """Leave a retained Seeder available while only its sibling feed changes.

    :returns: None.
    :raises AssertionError: A final unchanged receipt also reserves the date.
    """
    engine = StepScheduler()
    feed = TaskSpec(EXCHANGE, task_id="prices", argv=("feed", "uk"))
    link = TaskSpec(
        replace(EXCHANGE, task_instance_id="seeder.pricing.UK"),
        task_id="seeder",
        argv=("advance",),
        initial_state=TaskState.PAUSED,
    )
    daily = SeedBatch(
        1,
        "close",
        EXCHANGE.as_of_date,
        "pricing",
        "pricing.UK",
        "v1",
        (),
        (feed, link),
        scope=("", "london"),
    )
    send_events(engine, OPEN_TIME, LOCAL_WORKER, daily)
    change = replace(daily, tasks=(replace(feed, priority=7777), link))
    result = send_events(engine, OPEN_TIME, change)
    assert result.stop_requests and engine.has_pending_key(EXCHANGE)
    assert any(r.key == link.key and r.status == ImportStatus.UNCHANGED for r in result.receipts)
    assert not engine.has_pending_key(link.key)
    assert not engine.conflicts_with_scope(link.key, ("", "asia"))
    assert link.key not in engine.list_reserved_seeders()
    added = send_events(engine, OPEN_TIME, HistoricalWindow((replace(daily, tasks=(link,)),)))
    assert added.receipts[0].status == ImportStatus.REPLACED
    assert engine.tasks[link.key].task_instance_version == 1 and engine.switching == {EXCHANGE}


def test_discard_original_window():
    """Keep yesterday's release timer from waking a corrected price import.

    :returns: None.
    :raises AssertionError: A previous version changes the new release schedule.
    """
    clock = StepScheduler()
    early = TaskSpec(EXCHANGE, not_before=OPEN_TIME + MINUTE)
    send_events(clock, OPEN_TIME, early)
    later = replace(early, not_before=OPEN_TIME + 5 * MINUTE)
    frame = send_events(clock, OPEN_TIME, later)
    assert frame.next_at == OPEN_TIME + 5 * MINUTE
    assert clock.executions[1].outcome == TaskState.ABOLISHED
    assert clock.executions[2].attempt == 1
    assert clock.tasks[EXCHANGE].task_instance_version == 1


def test_replay_market_file(tmp_path):
    """Replay primary, identical, backup and primary definitions on one business date.

    :param tmp_path: Isolated folder for the price snapshot.
    :returns: None.
    :raises AssertionError: A replay revives an old revision or bypasses a pending stop.
    """
    file = tmp_path / "prices.json"
    scheduler = StepScheduler()
    bad = scheduler.import_seed(file, OPEN_TIME)
    assert bad.status == ImportStatus.REJECTED and "prices.json" in bad.reason
    assert scheduler.now is None and not scheduler.tasks
    primary = TaskSpec(
        EXCHANGE,
        task_id="open",
        argv=("feed", "main"),
        expected_exit_codes=[0, 2],
    )
    batch = SeedBatch(
        1, "morning", EXCHANGE.as_of_date, "quotes", "quotes.open", "feed.lclcfg", (), (primary,)
    )
    file.write_text(encode_batch(batch), encoding="utf8")
    assert scheduler.import_seed(file, OPEN_TIME) is None
    first = send_events(scheduler, OPEN_TIME, LOCAL_WORKER)
    assert first.receipts[0].status == ImportStatus.ADDED
    same = replace(
        batch, template="other.lclcfg", tasks=(replace(primary, expected_exit_codes=[2, 0, 0]),)
    )
    assert send_events(scheduler, OPEN_TIME, same).receipts[0].status == ImportStatus.UNCHANGED
    backup = replace(batch, seed_id="backup", tasks=(replace(primary, argv=("feed", "backup")),))
    waiting = send_events(scheduler, OPEN_TIME, backup)
    assert waiting.stop_requests == [1] and waiting.receipts[0].task_instance_version == 1
    assert scheduler.import_seed(file, OPEN_TIME) is None
    file.unlink()
    queued = scheduler.step_frame()
    assert [item.status for item in queued.receipts] == [ImportStatus.QUEUED]
    assert not queued.dispatches and queued.occupied == {"local": 1}
    scheduler.post_events(OPEN_TIME, TaskControl(EXCHANGE, ControlAction.FORCE_RERUN))
    assert "changing" in scheduler.step_frame().rejected[0]
    release = send_events(scheduler, OPEN_TIME + MINUTE, ExecutionSuperseded(1))
    assert [item.task_instance_version for item in release.receipts] == [1, 2]
    assert [item.outcome for item in release.completed] == [TaskState.ERROR, TaskState.ABOLISHED]
    assert [v.spec.argv[-1] for v in scheduler.versions[EXCHANGE]] == ["main", "backup", "main"]
    assert (
        release.dispatches[0].execution_id == 3 and release.dispatches[0].task_instance_version == 2
    )
    assert not send_events(scheduler, release.at, ExecutionFinished(1, 0)).completed
    scheduler.post_events(release.at, ExecutionSuperseded(3))
    assert "no pending" in scheduler.step_frame().rejected[0]
    assert scheduler.tasks[EXCHANGE].active_id == 3


def test_hold_whole_market_batch():
    """Hold a finished exchange result while a vendor stop is outstanding.

    :returns: None.
    :raises AssertionError: An early task escapes, a timeout frees capacity or ANY stalls.
    """
    scheduler = StepScheduler()
    sources = [TaskSpec(key, timeout=MINUTE, retries=2) for key in (EXCHANGE, VENDOR)]
    start = send_events(
        scheduler, OPEN_TIME, LOCAL_WORKER, *sources, TaskSpec(SNAPSHOT, TaskDependency(EXCHANGE))
    )
    ids = {item.key: item.execution_id for item in start.dispatches}
    a, b = ids[EXCHANGE], ids[VENDOR]
    send_events(scheduler, OPEN_TIME, ExecutionStarted(a), ExecutionStarted(b))
    frame = send_events(
        scheduler,
        OPEN_TIME + MINUTE,
        *(replace(x, priority=1) for x in sources),
        TaskSpec(ALERT),
        ExecutionFinished(a, 0),
    )
    assert frame.next_at is None and frame.occupied == {"local": 1}
    assert frame.stop_requests == [b] and ALERT not in scheduler.tasks
    assert not frame.dispatches and scheduler.executions[a].outcome == TaskState.SUCCESS
    assert frame.evaluations[SNAPSHOT].verdict == DependencyVerdict.WAITING
    assert all(item.status == ImportStatus.WAITING for item in frame.receipts)
    proxy = replace(EXCHANGE, task_instance_id="fx.proxy")
    other = replace(EXCHANGE, task_instance_id="fx.release")
    rule = DependencyGroup(
        DependencyRule.ANY,
        (TaskDependency(EXCHANGE), TaskDependency(proxy), TaskDependency(SNAPSHOT)),
    )
    independent = send_events(
        scheduler,
        frame.at,
        TaskSpec(proxy),
        TaskSpec(other, rule),
        TaskControl(proxy, ControlAction.SKIP),
    )
    assert [item.key for item in independent.dispatches] == [other]
    assert independent.dispatches[0].inputs[0].key == proxy
    committed = send_events(scheduler, frame.at + MINUTE, ExecutionSuperseded(b))
    assert {r.key for r in committed.receipts} == {EXCHANGE, VENDOR, ALERT}
    assert {e.key for e in committed.dispatches} == {EXCHANGE, VENDOR, ALERT}
    assert scheduler.executions[b].outcome == TaskState.ERROR
    assert scheduler.tasks[SNAPSHOT].state == TaskState.WAIT_DEPENDENCY


def test_reject_cycle_before_stopping_prices():
    """Refuse a reverse dependency without disturbing a live price reservation.

    :returns: None.
    :raises AssertionError: A rejected batch alters the graph, timer or worker.
    """
    scheduler = StepScheduler()
    prices = TaskSpec(EXCHANGE, timeout=MINUTE)
    send_events(
        scheduler, OPEN_TIME, LOCAL_WORKER, prices, TaskSpec(SNAPSHOT, TaskDependency(EXCHANGE))
    )
    send_events(scheduler, OPEN_TIME, ExecutionStarted(1))
    scheduler.post_events(
        OPEN_TIME, replace(prices, depends=TaskDependency(SNAPSHOT)), TaskSpec(VENDOR)
    )
    rejected = scheduler.step_frame()
    assert not rejected.stop_requests and "cycle" in rejected.rejected[0]
    assert VENDOR not in scheduler.tasks and rejected.next_at == OPEN_TIME + MINUTE
    assert rejected.occupied == {"local": 1} and len(scheduler.executions) == 2
    accepted = send_events(
        scheduler, OPEN_TIME, replace(prices, depends=TaskDependency(SNAPSHOT)), TaskSpec(SNAPSHOT)
    )
    assert accepted.stop_requests == [1]
    send_events(scheduler, OPEN_TIME, ExecutionSuperseded(1))
    assert scheduler.graph.downstream[SNAPSHOT] == {EXCHANGE}
    assert not scheduler.graph.downstream.get(EXCHANGE)
    assert scheduler.tasks[EXCHANGE].state == TaskState.WAIT_DEPENDENCY


def test_serialize_late_vendor_cycle():
    """Recheck an unresolved vendor against the activated graph before accepting it.

    :returns: None.
    :raises AssertionError: A competing submission introduces a cycle after the stop.
    """
    scheduler = StepScheduler()
    send_events(scheduler, OPEN_TIME, LOCAL_WORKER, TaskSpec(EXCHANGE))
    send_events(scheduler, OPEN_TIME, TaskSpec(EXCHANGE, TaskDependency(VENDOR)))
    deferred = send_events(scheduler, OPEN_TIME, TaskSpec(VENDOR, TaskDependency(EXCHANGE)))
    assert deferred.receipts[0].status == ImportStatus.QUEUED
    scheduler.post_events(OPEN_TIME, ExecutionSuperseded(1))
    rejected = scheduler.step_frame()
    assert "cycle" in rejected.rejected[0]
    assert VENDOR not in scheduler.tasks and not scheduler.switching
    assert scheduler.tasks[EXCHANGE].task_instance_version == 1
