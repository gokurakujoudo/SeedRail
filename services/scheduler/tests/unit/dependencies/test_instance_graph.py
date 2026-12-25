"""Check the dependency topology for daily portfolio reports."""

from itertools import permutations

import pytest
from scenarios.report_scenario import FRIDAY, make_report_key
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    DependencyRule,
    TaskDependency,
    TaskSpec,
)
from seedrail_scheduler.dependencies.instance_graph import InstanceGraph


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
        register_batch(graph, batch)
        assert a not in graph.order
        assert graph.downstream[a] == {b, c}
        before = graph.order
        with pytest.raises(ValueError, match="cycle"):
            register_batch(
                graph, [TaskSpec(make_report_key("monthly_report")), TaskSpec(a, TaskDependency(d))]
            )
        assert before == graph.order
        assert make_report_key("monthly_report") not in graph.tasks and a not in graph.tasks
        assert a not in graph.downstream.get(d, ())
        register_batch(graph, [TaskSpec(a)])
        assert register_batch(graph, batch) == set()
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
        register_batch(graph, [TaskSpec(a, TaskDependency(a))])
    with pytest.raises(ValueError, match="Another definition"):
        register_batch(graph, [TaskSpec(a), TaskSpec(a, priority=1)])
    assert not graph.tasks
    assert register_batch(graph, [TaskSpec(a), TaskSpec(a)]) == {a}
    assert register_batch(graph, [TaskSpec(a, priority=1)]) == {a}
    assert graph.tasks[a].spec.priority == 1
    assert graph.versions[a][0].spec.priority == 3000


def register_batch(graph, specs):
    """Activate portfolio definitions with no live worker reservations.

    :param graph: Portfolio reporting graph.
    :param specs: Proposed revisions.
    :returns: Keys changed by this batch.
    :raises ValueError: Conflicting or cyclic definitions.
    """
    changes = graph.plan_changes(specs)
    graph.activate_changes(changes, None)
    return set(changes)
