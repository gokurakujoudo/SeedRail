"""Check the dependency topology for daily portfolio reports."""

from itertools import permutations

import pytest
from scenarios.report_scenario import FRIDAY, make_report_key
from seedrail_scheduler.dependencies.instance_graph import InstanceGraph
from seedrail_scheduler.domain.task_definitions import (
    DependencyGroup,
    DependencyRule,
    TaskDependency,
    TaskSpec,
)


def test_topology_is_stable_and_late_cycle_rolls_back():
    """Reject a late cycle without losing the holdings graph or adding partial edges.

    :returns: None.
    :raises AssertionError: The observed dependency result differs from the expected outcome.
    """
    a = make_report_key("holdings", "source", FRIDAY)
    b, c, d, e = map(make_report_key, ("exposure", "valuation", "publish", "archive"))
    specs = [
        TaskSpec(b, TaskDependency(a)),
        TaskSpec(c, TaskDependency(a)),
        TaskSpec(d, DependencyGroup(DependencyRule.ALL, (TaskDependency(c), TaskDependency(b)))),
        TaskSpec(e),
    ]
    orders = set()
    for batch in permutations(specs):
        graph = InstanceGraph()
        graph.register_instances(batch)
        assert a not in graph.order
        assert graph.downstream[a] == {b, c}
        before = graph.order
        with pytest.raises(ValueError, match="cycle"):
            graph.register_instances(
                [TaskSpec(make_report_key("monthly_report")), TaskSpec(a, TaskDependency(d))]
            )
        assert before == graph.order
        assert make_report_key("monthly_report") not in graph.tasks and a not in graph.tasks
        assert a not in graph.downstream.get(d, ())
        graph.register_instances([TaskSpec(a)])
        assert graph.register_instances(batch) == set()
        assert graph.rank[a] < min(graph.rank[b], graph.rank[c])
        assert max(graph.rank[b], graph.rank[c]) < graph.rank[d]
        orders.add(graph.order)
    assert len(orders) == 1


def test_self_cycle_conflicts_and_immutable_definition():
    """Reject cyclic or conflicting price loads and deduplicate identical ones.

    :returns: None.
    :raises AssertionError: The observed dependency result differs from the expected outcome.
    """
    a = make_report_key("daily_prices")
    graph = InstanceGraph()
    with pytest.raises(ValueError, match="cycle"):
        graph.register_instances([TaskSpec(a, TaskDependency(a))])
    with pytest.raises(ValueError, match="Another definition"):
        graph.register_instances([TaskSpec(a), TaskSpec(a, priority=1)])
    assert not graph.tasks
    assert graph.register_instances([TaskSpec(a), TaskSpec(a)]) == {a}
    with pytest.raises(ValueError):
        graph.register_instances([TaskSpec(a, priority=1)])
    assert graph.tasks[a].spec.priority == 0
