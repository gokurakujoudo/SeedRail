"""Check resolved schedule inputs at the seeder boundary."""

from datetime import date, datetime, timedelta, timezone

from scenarios.settlement_scenario import DAY, LOCAL_WORKER
from seedrail_contracts.task_definitions import (
    InstanceKey,
    TaskSpec,
)
from seedrail_scheduler.runtime.scheduler_core import StepScheduler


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
