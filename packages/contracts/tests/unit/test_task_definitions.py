"""Validate business keys, dependency groups and time windows."""

from datetime import UTC, date, datetime, timedelta

import pytest
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    DependencyRule,
    InstanceKey,
    TaskDependency,
    TaskSpec,
    TaskState,
)

FRIDAY = date(2026, 12, 18)
MONDAY = date(2026, 12, 21)
CUTOFF = datetime(2026, 12, 21, 10, tzinfo=UTC)
MINUTE = timedelta(minutes=1)
BALANCE = InstanceKey("settlement.roll_balance.FX", MONDAY)
PRICES = InstanceKey("reports.daily_prices", MONDAY)


def test_distinguish_business_dates():
    """Preserve the rendered portfolio ID and separate trading dates.

    :returns: None.
    :raises AssertionError: IDs or dates silently collapse.
    """
    original = InstanceKey("positions.load.A", FRIDAY)
    assert original != InstanceKey("positions.load.a", FRIDAY)
    assert original != InstanceKey("positions.load.A", MONDAY)
    assert original != InstanceKey(" positions.load.A", FRIDAY)


@pytest.mark.parametrize(
    "rule,n",
    [
        (DependencyRule.ALL, 1),
        (DependencyRule.ANY, 0),
        (DependencyRule.EXACTLY_N, -1),
        (DependencyRule.AT_LEAST_N, 2),
        (DependencyRule.EXACTLY_N, None),
    ],
)
def test_invalid_threshold(rule, n):
    """Reject a vendor threshold that the chosen rule cannot use.

    :param rule: Price release rule.
    :param n: Proposed threshold.
    :returns: None.
    :raises AssertionError: The observed dependency result differs from the expected outcome.
    """
    with pytest.raises(ValueError):
        DependencyGroup(rule, (TaskDependency(PRICES),), n)


def test_invalid_time_and_empty_group():
    """Reject empty price groups, ambiguous timestamps and reversed windows.

    :returns: None.
    :raises AssertionError: The observed dependency result differs from the expected outcome.
    """
    with pytest.raises(ValueError):
        DependencyGroup(DependencyRule.ANY, ())
    with pytest.raises(ValueError, match="time zone"):
        TaskSpec(PRICES, not_before=datetime(2026, 1, 1))
    with pytest.raises(ValueError):
        TaskSpec(
            PRICES,
            not_before=datetime(2026, 1, 2, tzinfo=UTC),
            deadline=datetime(2026, 1, 1, tzinfo=UTC),
        )


def test_invalid_settlement_policy():
    """Reject bad settlement inputs with the offending values in the message.

    :returns: None.
    :raises AssertionError: A diagnostic omits its business context.
    """
    with pytest.raises(ValueError, match="task_instance_id"):
        InstanceKey("  ", CUTOFF.date())
    with pytest.raises(ValueError, match="roll_balance.*retries=-1"):
        TaskSpec(BALANCE, retries=-1)
    with pytest.raises(ValueError, match="roll_balance.*retry_delay=-1"):
        TaskSpec(BALANCE, retry_delay=-MINUTE)
    with pytest.raises(ValueError, match="roll_balance.*0:00:00"):
        TaskSpec(BALANCE, timeout=timedelta())


@pytest.mark.parametrize("codes", [0, "0", [True], [0, 1.5], ["1"], [None], {0}])
def test_reject_invalid_exit_codes(codes):
    """Reject ambiguous exit policies for the overnight reconciliation.

    :param codes: Invalid policy supplied by the configuration layer.
    :returns: None.
    :raises AssertionError: A malformed policy passes or the ledger context is missing.
    """
    with pytest.raises(ValueError, match="roll_balance.*expected_exit_codes"):
        TaskSpec(BALANCE, expected_exit_codes=codes)


def test_freeze_exit_codes():
    """Keep the import policy fixed when a caller edits the source list.

    :returns: None.
    :raises AssertionError: A changed input alters the registered policy.
    """
    codes = [2, 0, 2]
    spec = TaskSpec(BALANCE, expected_exit_codes=codes)
    codes.clear()
    assert spec.expected_exit_codes == (0, 2)
    assert spec == TaskSpec(BALANCE, expected_exit_codes=[0, 2])
    assert TaskSpec(BALANCE).expected_exit_codes is None
    assert TaskSpec(BALANCE, expected_exit_codes=[]) == TaskSpec(BALANCE)


def test_validate_initial_state():
    """Keep a newly imported ledger from bypassing its release conditions.

    :returns: None.
    :raises AssertionError: A seed starts ready, running or completed.
    """
    for state in TaskState:
        if state in (TaskState.INITIALIZED, TaskState.PAUSED):
            assert TaskSpec(BALANCE, initial_state=state).initial_state == state
        else:
            with pytest.raises(ValueError, match="roll_balance.*Initialized or Paused"):
                TaskSpec(BALANCE, initial_state=state)
