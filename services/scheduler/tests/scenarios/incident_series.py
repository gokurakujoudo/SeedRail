"""Replay operational incidents from market data through two valuation desks."""

from datetime import UTC, date, datetime, time, timedelta

from seedrail_contracts.seed_batches import SeedBatch
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    DependencyRule,
    InstanceKey,
    TaskDependency,
    TaskSpec,
)
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
    WorkerSnapshot,
)
from seedrail_scheduler.store.service_runtime import ServiceRuntime

MARKET_DAYS = {
    2: "failure",
    3: "error",
    4: "cancelled",
    5: "skipped",
    6: "overdue",
    9: "interrupt",
    10: "fix",
    11: "withdraw",
    12: "backup",
    13: "retry",
    16: "regression",
    17: "hold",
    18: "normal",
    19: "delay",
    20: "late_fix",
}


def replay_incidents(engine: ServiceRuntime) -> None:
    """Record real Scheduler decisions for independent settlement dates.

    Commands are placeholders. An in-process desk supplies deterministic Worker facts.
    No task or dependency result is written directly to the journal.

    :param engine: Fresh isolated Scheduler service journal.
    :returns: None.
    :raises ValueError: The journal already contains a later event.
    """
    for day, event in MARKET_DAYS.items():
        replay_session(engine, date(2026, 11, day), event)


def replay_session(engine: ServiceRuntime, day: date, event: str) -> None:
    """Propagate a price feed incident through valuation, publication and reporting.

    :param engine: Simulated isolated exchange.
    :param day: Business date shared by the participating desks.
    :param event: Incident name or a clean reference day.
    :returns: None.
    :raises ValueError: An input is not replayable at this point in the timeline.
    """
    start = datetime.combine(day, time(8), tzinfo=UTC)
    minute = timedelta(minutes=1)
    price, backup, alert, exact = [
        InstanceKey("market.UK." + name, day)
        for name in ("price", "backup", "incident", "exit_alarm")
    ]
    value, publish, daily, reserve, strict = [
        InstanceKey("fund.UK." + name, day)
        for name in ("valuation", "publish", "report", "standby_nav", "machine_only")
    ]
    desk = WorkerSnapshot("replay-desk", 10)

    def register_group(name, definitions):
        """Freeze the same scope and command conventions for both desks.

        :param name: Group template ID.
        :param definitions: Definitions for this desk only.
        :returns: Seed snapshot for this date.
        """
        return SeedBatch(
            1, str(day) + name, day, name, name + ".UK", "incident_replay", (), tuple(definitions)
        )

    def make_order(key, condition=None, deadline=None, **options):
        """Give the Scheduler a bounded time window and explicit successful exit.

        :param key: Logical business task.
        :param condition: Required market or valuation fact.
        :param deadline: Minutes after opening or no limit.
        :param options: Per-task policy changes.
        :returns: Harmless demonstration order.
        """
        return TaskSpec(
            key,
            condition,
            task_id=key.task_instance_id.split(".")[-1],
            argv=("python", "-c", f"print('Replay {key.task_instance_id} {day}')"),
            expected_exit_codes=(0,),
            deadline=start + minute * deadline if deadline else None,
            **options,
        )

    engine.commit_inputs(
        start,
        register_group(
            "market",
            [
                make_order(
                    price,
                    deadline=1 if event == "overdue" else None,
                    retries=int(event == "retry"),
                    retry_delay=minute,
                    not_before=start + minute if event == "hold" else None,
                ),
                make_order(backup, not_before=start + minute),
                make_order(alert, TaskDependency(price, "FailureGroup")),
                make_order(exact, TaskDependency(price, "Failure")),
            ],
        ),
        register_group(
            "fund",
            [
                make_order(value, TaskDependency(price), 3),
                make_order(publish, TaskDependency(value), 5),
                make_order(daily, TaskDependency(publish), 7),
                make_order(
                    reserve,
                    DependencyGroup(
                        DependencyRule.ANY,
                        (
                            TaskDependency(price, "SuccessGroup"),
                            TaskDependency(backup, "SuccessGroup"),
                        ),
                    ),
                    4,
                ),
                make_order(
                    strict, TaskDependency(price, "Success"), 6, not_before=start + 2 * minute
                ),
            ],
        ),
        WorkerSnapshot("replay-desk", 0),
    )
    action = {
        "cancelled": ControlAction.CANCEL,
        "skipped": ControlAction.SKIP,
        "hold": ControlAction.PAUSE,
    }.get(event)
    if action:
        engine.commit_inputs(start, TaskControl(price, action))
    engine.commit_inputs(start + minute * (2 if event == "overdue" else 0), desk)
    for tick in range(2 if event == "overdue" else 0, 10):
        now = start + minute * tick
        if (event == "fix" and tick == 2) or (event == "late_fix" and tick == 4):
            engine.commit_inputs(
                now,
                TaskControl(
                    price,
                    ControlAction.MARK_AS_SUCCESS,
                    reason="The custodian supplied a verified closing price.",
                    principal="alice",
                ),
            )
        if tick == 1 and event in ("withdraw", "regression"):
            engine.commit_inputs(
                now,
                TaskControl(
                    price,
                    ControlAction.ABOLISH if event == "withdraw" else ControlAction.FORCE_RERUN,
                ),
            )
        engine.commit_inputs(now, desk)
        for _ in range(8):
            pending = [
                e
                for e in engine.executions.values()
                if e.key.as_of_date == day and e.worker and e.finished_at is None
            ]
            if not pending:
                break
            reports = []
            for order in pending:
                eid = order.execution_id
                if not order.started_at:
                    reports.append(ExecutionStarted(eid))
                if order.key == price:
                    if event == "interrupt":
                        reports.append(TaskControl(price, ControlAction.INTERRUPT))
                        continue
                    if event == "delay" and tick < 4:
                        continue
                    if event == "error":
                        reports.append(
                            ExecutionFinished(eid, error="Feed process lost its network mount.")
                        )
                        continue
                    if (
                        event in ("failure", "fix", "backup", "late_fix")
                        or (event == "retry" and order.attempt == 1)
                        or (event == "regression" and order.attempt == 2)
                    ):
                        reports.append(ExecutionFinished(eid, 7))
                        continue
                if order.key == backup and event not in ("backup", "normal", "retry", "delay"):
                    reports.append(ExecutionFinished(eid, 8))
                    continue
                reports.append(ExecutionFinished(eid, 0))
            if not reports:
                break
            engine.commit_inputs(now, *reports)


def replay_carry(engine: ServiceRuntime, include_market: bool = False) -> None:
    """Follow a corrected Friday price through forty-four closing balances.

    :param engine: Empty exercise journal.
    :param include_market: Also register the independent November incident series.
    :returns: None. The registrar and simulated Worker advance in business date order.
    :raises ValueError: A date or registration conflicts with an existing journal.
    """
    previous = None
    day = date(2026, 10, 23)
    worker = WorkerSnapshot("replay-desk", 4)
    while day <= date(2026, 12, 23):
        if day.weekday() < 5:
            stamp = datetime.combine(day, time(6), tzinfo=UTC)
            price, value, total = [
                InstanceKey("carry.UK." + name, day) for name in ("price", "value", "cumulative")
            ]
            needs = [TaskDependency(value)]
            if previous:
                needs.append(TaskDependency(previous))
            specs = tuple(
                TaskSpec(
                    key,
                    depends,
                    task_id=name,
                    argv=("python", "-c", f"print('Revalue {name} for {day}')"),
                    expected_exit_codes=(0,),
                )
                for key, name, depends in [
                    (price, "price", None),
                    (value, "value", TaskDependency(price, "SuccessGroup")),
                    (total, "cumulative", DependencyGroup(DependencyRule.ALL, tuple(needs))),
                ]
            )
            batch = SeedBatch(
                1, "daily-" + str(day), day, "carry", "carry.UK", "cumulative_nav", (), specs
            )
            engine.commit_inputs(stamp, batch, worker)
            for key in (price, value, total):
                eid = engine.tasks[key].active_id
                engine.commit_inputs(stamp, ExecutionStarted(eid), ExecutionFinished(eid, 0))
            previous = total
            if include_market and day.month == 11 and day.day in MARKET_DAYS:
                replay_session(engine, day, MARKET_DAYS[day.day])
        day += timedelta(days=1)
