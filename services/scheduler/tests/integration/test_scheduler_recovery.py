"""Compare SQLite and memory through a weekend price correction with repeated restarts."""

from dataclasses import replace

from scenarios.pricing_scenario import EXCHANGE, LOCAL_WORKER, MINUTE, OPEN_TIME, SNAPSHOT, VENDOR
from seedrail_contracts.seed_batches import SeedBatch, encode_batch
from seedrail_contracts.task_definitions import TaskDependency, TaskSpec, TaskState
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionFinished,
    ExecutionStarted,
    ExecutionSuperseded,
    TaskControl,
)
from seedrail_scheduler.runtime.scheduler_core import StepScheduler
from seedrail_scheduler.store.hook_delivery import HookSubscription
from seedrail_scheduler.store.sqlite_scheduler import SQLiteScheduler


def test_reopen_each_market_frame(tmp_path):
    """Replay a price-source switch, pause, retry, withdrawal and manual recovery.

    :param tmp_path: Local exchange database and one-shot Seed file.
    :returns: None.
    :raises AssertionError: Restart affects evidence, next wakeup, history or published notifications.
    """
    path = tmp_path / "trading.db"
    file = tmp_path / "prices.json"
    primary = TaskSpec(
        EXCHANGE,
        task_id="open",
        argv=("price", "交易所"),
        retries=1,
        retry_delay=2 * MINUTE,
        timeout=5 * MINUTE,
        expected_exit_codes=[0],
    )
    held = TaskSpec(
        VENDOR,
        task_id="vendor",
        argv=("fallback",),
        initial_state=TaskState.PAUSED,
        deadline=OPEN_TIME + MINUTE,
    )
    report = TaskSpec(
        SNAPSHOT,
        TaskDependency(EXCHANGE),
        task_id="publish",
        argv=("publish",),
    )
    batch = SeedBatch(
        1,
        "original",
        EXCHANGE.as_of_date,
        "pricing",
        "pricing.A",
        "行情.lclcfg",
        (("portfolio", "A"),),
        (primary, held, report),
    )
    file.write_text(encode_batch(batch), encoding="utf8")
    memory = StepScheduler()
    assert memory.import_seed(file, OPEN_TIME) is None
    with SQLiteScheduler(path) as store:
        assert store.import_seed(file, OPEN_TIME) is None
    file.unlink()
    published = []
    expected = []
    subscription = HookSubscription("audit", published.append)

    def compare_frame(minutes, *events):
        """Commit inputs and restart on both sides of the frame boundary.

        :param minutes: Minutes after the market opens.
        :param events: Same-instant updates to both runtimes.
        :returns: The resulting reference frame.
        :raises AssertionError: Saved and reference timelines diverge.
        """
        at = OPEN_TIME + minutes * MINUTE
        if events:
            memory.post_events(at, *events)
            with SQLiteScheduler(path) as store:
                store.post_events(at, *events)
        frame = memory.step_frame()
        assert frame.at == at and not frame.rejected
        expected.extend(frame.notifications)
        with SQLiteScheduler(path) as store:
            assert store.step_frame() == frame
        with SQLiteScheduler(path) as store:
            assert store.now == memory.now and store.get_next_time() == memory.get_next_time()
            assert store.tasks == memory.tasks and store.versions == memory.versions
            assert store.executions == memory.executions and store.switching == memory.switching
            assert store.graph.order == memory.graph.order
            store.hooks.deliver_pending(subscription)
            assert [m.event for m in published] == expected
            assert [m.event_id for m in published] == list(range(1, len(expected) + 1))
        return frame

    first = compare_frame(0, LOCAL_WORKER).dispatches[0]
    compare_frame(0, ExecutionStarted(first.execution_id))
    backup = replace(primary, argv=("price", "备用"))
    revised = replace(batch, seed_id="backup", tasks=(backup, replace(held, argv=("new",))))
    assert compare_frame(0, revised).stop_requests == [first.execution_id]
    assert memory.switching == {EXCHANGE, VENDOR}
    assert memory.tasks[SNAPSHOT].state == TaskState.WAIT_DEPENDENCY
    second = compare_frame(1, ExecutionSuperseded(first.execution_id)).dispatches[0]
    assert second.task_instance_version == 1
    compare_frame(1, ExecutionStarted(second.execution_id))
    attempt = compare_frame(2, ExecutionFinished(second.execution_id, 8))
    assert attempt.next_at == OPEN_TIME + 4 * MINUTE
    compare_frame(2, TaskControl(VENDOR, ControlAction.RESUME))
    assert memory.tasks[VENDOR].phase == TaskState.OVERDUE
    retry = compare_frame(4).dispatches[0]
    release = compare_frame(
        4, ExecutionStarted(retry.execution_id), ExecutionFinished(retry.execution_id, 0)
    ).dispatches[0]
    compare_frame(4, TaskControl(EXCHANGE, ControlAction.ABOLISH))
    assert memory.tasks[EXCHANGE].state == TaskState.ABOLISHED
    rerun = compare_frame(4, TaskControl(EXCHANGE, ControlAction.FORCE_RERUN)).dispatches[0]
    compare_frame(4, ExecutionStarted(rerun.execution_id))
    assert compare_frame(9).completed[0].outcome == TaskState.ERROR
    assert memory.executions[release.execution_id].inputs[0].execution_id == retry.execution_id
    assert memory.tasks[EXCHANGE].state == TaskState.ERROR
    assert memory.tasks[EXCHANGE].active_id is None and memory.tasks[EXCHANGE].retry_at is None
    note = "Approved vendor file imported directly into the pricing store."
    confirm = TaskControl(
        EXCHANGE,
        ControlAction.MARK_AS_SUCCESS,
        1,
        expected_execution_id=rerun.execution_id,
        expected_state=TaskState.ERROR,
        expected_correction=0,
        reason=note,
        principal="market.supervisor",
    )
    compare_frame(10, confirm)
    compare_frame(11, ExecutionFinished(rerun.execution_id, 0))
    with SQLiteScheduler(path) as restored:
        record = restored.executions[rerun.execution_id]
        assert record.state == TaskState.MANUALLY_SUCCEEDED
        assert record.outcome == TaskState.ERROR and record.exit_code is None
        (decision,) = record.corrections
        assert decision.reason == note and decision.principal == "market.supervisor"
        assert restored.tasks[EXCHANGE].result_id == record.execution_id
        assert restored.executions[release.execution_id].inputs == release.inputs
