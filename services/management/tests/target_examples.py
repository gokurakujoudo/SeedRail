"""Drive a Friday opening auction with fixed timestamps and versioned UK quotes."""

from datetime import UTC, datetime, timedelta

import httpx
from seedrail_contracts.task_definitions import InstanceKey, TaskSpec, TaskState
from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted
from seedrail_scheduler.store.service_runtime import ServiceRuntime

OPEN = datetime(2026, 12, 11, 9, tzinfo=UTC)
MINUTE = timedelta(minutes=1)
QUOTE = InstanceKey("primary_quotes.UK", OPEN.date())
KEY = dict(task_instance_id=QUOTE.task_instance_id, as_of_date=QUOTE.as_of_date.isoformat())
LIMITS = {"normal_retries", "remaining_retries", "registered_deadline"}


def prepare_auction(engine: ServiceRuntime) -> None:
    """Dispatch execution 41 without advancing to its exit.

    :param engine: A single pricing node with no prior executions.
    :returns: None.
    """
    early = OPEN - MINUTE
    portfolios = (
        TaskSpec(InstanceKey(f"fund_{i}", OPEN.date()), initial_state=TaskState.PAUSED)
        for i in range(37)
    )
    engine.commit_inputs(early, *portfolios)
    for minute in (10, 11, 12):
        engine.commit_inputs(early, TaskSpec(QUOTE, not_before=OPEN + minute * MINUTE))
    engine.commit_inputs(
        early,
        TaskSpec(
            QUOTE,
            not_before=OPEN - 10 * MINUTE,
            deadline=OPEN + 30 * MINUTE,
            retries=2,
            retry_delay=5 * MINUTE,
            expected_exit_codes=(0,),
            argv=("check-quotes.exe",),
        ),
    )


def stage_quotes(engine: ServiceRuntime) -> None:
    """Build the fourth quote version after staging the other portfolios for the opening.

    :param engine: A single pricing node with no prior executions.
    :returns: None.
    :raises AssertionError: The third revision does not enter its first retry at 09:00.
    """
    prepare_auction(engine)
    engine.commit_inputs(OPEN, ExecutionStarted(41), ExecutionFinished(41, 2))
    task = engine.tasks[QUOTE]
    assert task.task_instance_version == 3 and task.attempts == [41, 42]
    assert task.retry_at == OPEN + 5 * MINUTE and task.active_id == 42
    assert engine.executions[41].outcome == "Failure" and not engine.list_bindings("market")


async def read_quote(desk: httpx.AsyncClient) -> dict[str, object]:
    """Read one exact version and attempt through the permission filter.

    :param desk: Management client signed in as the first operator.
    :returns: The current quote projection.
    :raises AssertionError: The response points to another task or version.
    """
    row = (await desk.get("instances/detail", params=KEY)).raise_for_status().json()
    assert row["key"] == KEY and row["version"] == 3
    return row


def bind_action(row: dict[str, object], action: str, request: str) -> dict[str, object]:
    """Freeze the three preconditions from the same authorized detail.

    :param row: Instance the operator inspected.
    :param action: User's choice.
    :param request: Persistent desk identifier.
    :returns: A complete control request.
    """
    return dict(
        request_id=request,
        action=action,
        key=row["key"],
        expected_version=row["version"],
        expected_source=row["source"],
        expected_execution_id=row["latest_id"],
        expected_state=row["state"],
        expected_correction=row["correction_count"],
    )
