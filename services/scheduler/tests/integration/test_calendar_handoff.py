"""Check resolved schedule inputs at the seeder boundary."""

import asyncio
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from scenarios.settlement_scenario import DAY, LOCAL_WORKER
from seedrail_contracts.task_definitions import (
    InstanceKey,
    TaskSpec,
    TaskState,
)
from seedrail_scheduler.runtime.scheduler_core import StepScheduler
from seedrail_seeder.task_templates import preview_seed
from seedrail_seeder.template_inputs import SeedRequest


def test_calendar_resolved_times_and_seeder_command_are_opaque():
    """Respect task-specific market dates and preserve the next seeder command.

    :returns: None.
    :raises AssertionError: The observed schedule differs from the expected outcome.
    """
    # Each task uses a timestamp already resolved against its own calendar.
    group = "positions"
    as_of_date = date(2026, 12, 21)
    a, b, seed = (
        InstanceKey(f"{group}.{name}.A", as_of_date)
        for name in ["load_equities", "load_bonds", "seed_next_date"]
    )
    zone = timezone(timedelta(hours=8))
    friday = datetime(2026, 12, 18, 17, tzinfo=zone)
    thursday = friday - DAY
    argv = (
        "seedrail-seeder",
        "seed",
        "--as-of",
        "20261224",
        "-o",
        "template",
        "positions.lclcfg",
        "-o",
        "output",
        "positions.json",
        "-o",
        "parameters.portfolio",
        "A",
    )
    scheduler = StepScheduler()
    scheduler.post_events(
        thursday - DAY,
        LOCAL_WORKER,
        TaskSpec(a, not_before=friday),
        TaskSpec(b, not_before=thursday),
        TaskSpec(seed, not_before=friday + 3 * DAY, argv=argv),
    )
    frames = scheduler.run_timeline()
    assert [(frame.at, x.key) for frame in frames for x in frame.dispatches] == [
        (thursday, b),
        (friday, a),
        (friday + 3 * DAY, seed),
    ]
    assert scheduler.tasks[seed].spec.argv == argv
    assert len(scheduler.tasks) == 3  # Only the seeder creates the next business date.


def test_settle_two_dates_on_tuesday():
    """Dispatch two settlements on Tuesday while only Friday needs the weekly report.

    :returns: None.
    :raises AssertionError: A holiday causes a lost settlement or a duplicate report.
    """
    scheduler = StepScheduler()
    zone = timezone(timedelta(hours=8))
    friday, monday = date(2026, 12, 18), date(2026, 12, 21)
    for day, target in [(friday, monday), (monday, date(2026, 12, 22))]:
        batch = asyncio.run(
            preview_seed(
                SeedRequest(
                    template=Path("tests/scenarios/group_1.lclcfg"), as_of_date=day, parameters={}
                )
            )
        )
        settlement, report, rollover = batch.tasks
        assert settlement.argv[-1] == str(day)
        assert report.skip_when is (day == monday)
        assert rollover.argv[3] == target.strftime("%Y%m%d")
        assert rollover.argv[-1] == target.strftime("%Y%m%d")
        scheduler.post_events(datetime.combine(day, datetime.min.time(), zone), LOCAL_WORKER, batch)
    dispatches = {}
    for frame in scheduler.run_timeline():
        assert not frame.rejected
        for job in frame.dispatches:
            dispatches[job.key] = frame.at
    assert scheduler.tasks[InstanceKey("group_1().B", monday)].state == TaskState.SKIPPED
    assert InstanceKey("group_1().B", monday) not in dispatches
    assert dispatches[InstanceKey("group_1().B", friday)] == datetime(2026, 12, 18, 10, tzinfo=zone)
    for day in (friday, monday):
        assert dispatches[InstanceKey("group_1().A", day)] == datetime(2026, 12, 22, 9, tzinfo=zone)
