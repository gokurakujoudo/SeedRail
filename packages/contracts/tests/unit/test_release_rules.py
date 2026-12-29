"""Exercise reusable pricing rules with no running service or scheduler import."""

from datetime import date

import pytest
from seedrail_contracts.release_rules import (
    DependencyVerdict,
    judge_outcome,
    normal_exit,
    select_conditions,
)
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    DependencyRule,
    InstanceKey,
    TaskDependency,
    TaskSpec,
    TaskState,
)

UK = InstanceKey('fund_nav("UK").check_limits', date(2026, 12, 18))
MATCH = DependencyVerdict.SATISFIED
MISS = DependencyVerdict.IMPOSSIBLE
PENDING = DependencyVerdict.WAITING


def test_compare_natural_returns() -> None:
    """Accept unrestricted exits while preserving a nonstandard success code.

    :returns: None.
    :raises AssertionError: Previewing a code changes the actual acceptance policy.
    """
    for spec in (TaskSpec(UK), TaskSpec(UK, expected_exit_codes=[])):
        assert spec.expected_exit_codes is None
        for code in (0, 2, 3, 99, -2, 2**63 + 1):
            assert normal_exit(code, spec.expected_exit_codes) == "Success"
    assert normal_exit(2, []) == TaskState.SUCCESS
    assert normal_exit(0, [2]) == TaskState.FAILURE
    assert normal_exit(2, [2]) == TaskState.SUCCESS
    assert normal_exit(99, [0]) == TaskState.FAILURE
    assert normal_exit(3, [0]) == TaskState.FAILURE
    unique = TaskSpec(UK, expected_exit_codes=[2, -1, 0, 2])
    assert unique.expected_exit_codes == (-1, 0, 2)
    assert unique == TaskSpec(UK, expected_exit_codes=[0, -1, 2])


def test_rollover_policy() -> None:
    """A continuation skips an inactive group only after a normal exit.

    :returns: None.
    :raises AssertionError: A rollover accepts the wrong code or treats an error as a skip.
    """
    for code, expected in [(0, "Success"), (2, "Failure"), (3, "Skipped"), (99, "Failure")]:
        assert normal_exit(code, [0], seeder=True) == expected
    for invalid in (None, [], [2], [0, 3]):
        with pytest.raises(ValueError, match="continuation"):
            normal_exit(3, invalid, seeder=True)


def test_same_upstream_different_requirements() -> None:
    """A single corrected or skipped limits check affects distinct declared branches.

    :returns: None.
    :raises AssertionError: The rule loses a state or merges two paths by identity.
    """
    default = TaskDependency(UK)
    success = TaskDependency(UK, "SuccessGroup")
    natural = TaskDependency(UK, "Success")
    exact = DependencyGroup(DependencyRule.EXACTLY_N, (default, success, natural), 2)
    for state, expected, verdict in (
        (TaskState.SUCCESS, [MATCH, MATCH, MATCH], MISS),
        (TaskState.MANUALLY_SUCCEEDED, [MATCH, MATCH, MISS], MATCH),
        (TaskState.SKIPPED, [MATCH, MISS, MISS], MISS),
        (TaskState.FAILURE, [MISS, MISS, MISS], MISS),
    ):
        results = [judge_outcome(leaf, state) for leaf in (default, success, natural)]
        assert results == expected
        choice = select_conditions(exact, results, settled=True)
        assert choice.verdict == verdict and choice.settled
        assert list(choice.positions) == [0, 1, 2]
    for state in (None, TaskState.INTERRUPTED, TaskState.WAIT_TIME, TaskState.RUNNING):
        assert judge_outcome(success, state) == PENDING


def test_count_by_position() -> None:
    """Preserve settlement and ordered evidence when a nested rule releases early.

    :returns: None.
    :raises AssertionError: An early match settles an unfinished nested condition.
    """
    gate = TaskDependency(UK)
    feeds = tuple(
        TaskDependency(InstanceKey(f'market_close("UK").{name}', UK.as_of_date))
        for name in ("primary_quotes", "backup_quotes", "fx_fix")
    )
    inner = DependencyGroup(DependencyRule.ANY, feeds)
    early = select_conditions(inner, [PENDING, MATCH, MATCH], False)
    assert early.verdict == MATCH and not early.settled
    assert (early.required, early.matched, early.waiting) == (1, 2, 1)
    assert list(early.positions) == [1]
    outer = DependencyGroup(DependencyRule.EXACTLY_N, (inner, gate), 1)
    choice = select_conditions(outer, [early.verdict, MISS], early.settled)
    assert choice.verdict == PENDING and not choice.settled and choice.waiting == 0
    assert list(choice.positions) == [0, 1]
    assert select_conditions(outer, [MATCH, MISS], True).verdict == MATCH
    minimum = DependencyGroup(DependencyRule.AT_LEAST_N, feeds, 2)
    assert select_conditions(minimum, [MISS, MATCH, PENDING], False).verdict == PENDING
    assert select_conditions(minimum, [MISS, MISS, PENDING], False).verdict == MISS
    assert list(select_conditions(minimum, [MATCH, MATCH, MATCH], True).positions) == [0, 1]
    repeated = DependencyGroup(DependencyRule.AT_LEAST_N, (gate, gate, feeds[0]), 2)
    used = select_conditions(repeated, [MATCH, MATCH, PENDING], False)
    assert used.verdict == MATCH and not used.settled
    assert used.matched == 2 and list(used.positions) == [0, 1]
