"""Check the dependency graph shared by preview and registration."""

from datetime import date

import pytest
from seedrail_contracts.dependency_order import iterate_targets, order_tasks
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    DependencyRule,
    InstanceKey,
    TaskDependency,
)


def test_order_price_sources():
    """Keep a missing vendor unresolved and reject a fully bound reporting cycle.

    :returns: None.
    :raises AssertionError: Preview loses source order or admits a cyclic publication.
    """
    feed, missing, report = [
        InstanceKey(name, date(2026, 12, 21)) for name in ("quote", "vendor", "publish")
    ]
    rule = DependencyGroup(DependencyRule.ANY, (TaskDependency(missing), TaskDependency(feed)))
    assert list(iterate_targets(rule)) == [missing, feed]
    graph = {report: frozenset(iterate_targets(rule)), feed: frozenset()}
    assert order_tasks(graph) == (feed, report)
    with pytest.raises(ValueError, match="cycle.*vendor"):
        order_tasks(graph | {missing: frozenset({report})})
