"""Drive ten consecutive dates through the persisted step scheduler."""

import asyncio
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from seedrail_contracts.task_definitions import InstanceKey, TaskState
from seedrail_scheduler.domain.execution_records import (
    ExecutionFinished,
    ExecutionStarted,
    WorkerSnapshot,
)
from seedrail_scheduler.store.service_runtime import ServiceRuntime
from seedrail_seeder.task_templates import preview_seed
from seedrail_seeder.template_inputs import SeedRequest

START = datetime(2026, 12, 7, tzinfo=UTC)
END = START + timedelta(days=10)
GROUPS = ("market_close", "fund_nav")


async def load_close(name, day):
    """Resolve one business date with the first carry date explicitly supplied.

    :param name: Test-owned market or fund template name.
    :param day: Business date requested by a manual seed or predecessor.
    :returns: Ten frozen tasks with one recoverable custody import.
    :raises ValueError: The template or runtime parameters are invalid.
    """
    batch = await preview_seed(
        SeedRequest(
            template=Path("tests/scenarios") / (name + ".lclcfg"),
            as_of_date=day,
            parameters={"first_day": "20261207"},
        )
    )
    return replace(
        batch,
        tasks=tuple(
            replace(t, retries=1, retry_delay=timedelta(minutes=5))
            if t.task_id == "custody_positions"
            else t
            for t in batch.tasks
        ),
    )


async def play_close(engine):
    """Follow real Seeder targets within the window and inject timed Worker replies.

    :param engine: Empty service runtime on a private SQLite journal.
    :returns: Business-day dispatch counts, unresolved next dates and frame count.
    :raises AssertionError: A frame rejects a command or leaks capacity.
    """
    batches = [await load_close(name, START.date()) for name in GROUPS]
    engine.post_events(START, WorkerSnapshot("market", 4), *batches)
    counts = Counter()
    targets = []
    frames = 0
    for index in range(10):
        instant = START + timedelta(days=index)
        midnight = instant + timedelta(days=1)
        while (at := engine.get_next_time()) is not None and at < midnight:
            frame = engine.step_frame()
            frames += 1
            assert not frame.rejected and frames < 1000
            for job in frame.dispatches:
                key = job.key
                assert at.date() == key.as_of_date
                counts[at.date()] += 1
                task = engine.tasks[key]
                failed = (index == 4 and task.spec.task_id == "primary_quotes") or (
                    index == 7
                    and task.spec.task_id == "custody_positions"
                    and len(task.attempts) == 1
                )
                finish = at + timedelta(seconds=20)
                engine.post_events(at + timedelta(seconds=1), ExecutionStarted(job.execution_id))
                if task.spec.task_id == "seeder":
                    target = datetime.strptime(task.spec.argv[3], "%Y%m%d").date()
                    targets.append((key.as_of_date, target))
                    if target < END.date():
                        batch = await load_close(task.source.task_group_template_id, target)
                        engine.post_events(finish, batch)
                engine.post_events(finish, ExecutionFinished(job.execution_id, 2 if failed else 0))
        assert not engine.advance_clock(midnight - timedelta.resolution)
        assert not engine.list_bindings("market")
        assert counts[instant.date()] == (0 if index in (5, 6) else 21 if index == 7 else 20)
    return counts, targets, frames


def replay_close(path):
    """Reopen the completed journal and check cross-date links before rendering it.

    :param path: Test-owned Scheduler database.
    :returns: Daily counts and simulated frames.
    :raises AssertionError: The observed states, retry or evidence diverge.
    :raises sqlite3.Error: The test journal could not be opened.
    """
    with ServiceRuntime(path) as engine:
        counts, targets, frames = asyncio.run(play_close(engine))
    friday = (START + timedelta(days=4)).date()
    monday = (START + timedelta(days=7)).date()
    assert len(targets) == 16 and targets.count((friday, monday)) == 2
    assert sum(day == END.date() for _, day in targets) == 2
    with ServiceRuntime(path) as engine:
        assert Counter(t.state for t in engine.tasks.values()) == {
            TaskState.SUCCESS: 159,
            TaskState.FAILURE: 1,
        }
        assert Counter(e.state for e in engine.executions.values()) == {
            TaskState.SUCCESS: 159,
            TaskState.FAILURE: 2,
        }
        assert Counter(e.outcome for e in engine.executions.values()) == {
            TaskState.SUCCESS: 159,
            TaskState.FAILURE: 2,
        }
        primary = engine.tasks[InstanceKey('market_close("UK").primary_quotes', friday)]
        assert primary.state == TaskState.FAILURE
        (failed,) = primary.attempts
        assert engine.executions[failed].exit_code == 2
        for group, carry, publish in [
            ("market_close", "carry_close", "publish_prices"),
            ("fund_nav", "carry_nav", "publish_nav"),
        ]:
            task = engine.tasks[InstanceKey(f'{group}("UK").{carry}', monday)]
            assert engine.executions[task.attempts[0]].inputs[0].key == InstanceKey(
                f'{group}("UK").{publish}', friday
            )
        custody = engine.tasks[
            InstanceKey('fund_nav("UK").custody_positions', START.date() + timedelta(days=7))
        ]
        prior, retry = [engine.executions[n] for n in custody.attempts]
        assert prior.outcome == TaskState.FAILURE and prior.exit_code == 2
        assert retry.outcome == custody.state == TaskState.SUCCESS and retry.exit_code == 0
        assert prior.execution_id != retry.execution_id
        assert retry.dispatched_at - prior.finished_at == timedelta(minutes=5)
        choice = engine.tasks[InstanceKey('market_close("UK").choose_quotes', friday)]
        assert any(
            f.key.task_instance_id.endswith("backup_quotes") and f.state == TaskState.SUCCESS
            for f in engine.executions[choice.attempts[0]].inputs
        )
    return counts, frames
