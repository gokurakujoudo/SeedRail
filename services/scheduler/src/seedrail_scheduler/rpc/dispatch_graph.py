"""Traverse authorized first-dispatch evidence without consulting today's topology."""

from collections import deque
from dataclasses import dataclass, field

from seedrail_contracts.task_definitions import InstanceKey, TaskState
from seedrail_scheduler.dependencies.condition_trace import explain_conditions
from seedrail_scheduler.domain.dispatch_observations import CandidateObservation
from seedrail_scheduler.domain.execution_records import DependencyVerdict, TaskExecution

from .runtime_access import RuntimeAccess


@dataclass
class GraphNode:
    """Collect visible incoming edges and their earliest matching condition.

    :param fields: Public facts for one historical attempt.
    :param parents: Display edges indexed by key and observed execution.
    :param observation: Last state and version hold seen by a visible consumer.
    """

    fields: dict[str, object]
    parents: dict[tuple[InstanceKey, int | None], dict[str, object]] = field(
        default_factory=dict[tuple[InstanceKey, int | None], dict[str, object]]
    )
    observation: tuple[TaskState | None, bool] | None = None

    def record_observation(self, state: TaskState | None, switching: bool) -> None:
        """Compare observations independently of the execution's current result.

        :param state: State the downstream task saw at dispatch.
        :param switching: Whether the Scheduler was replacing the upstream version.
        :returns: None. Flag any disagreement among visible consumers.
        """
        previous = self.observation
        self.observation = state, switching
        if previous is not None and previous != self.observation:
            self.fields["varied"] = True


class DispatchGraph:
    """Trace each attempt using its own observation time and folder grants."""

    def __init__(self, reader: RuntimeAccess, root: TaskExecution, cells: int) -> None:
        """Anchor navigation to a single execution, even after a rerun or reassignment.

        :param reader: Verified directory grants and writer snapshot.
        :param root: Authorized center execution.
        :param cells: Maximum nodes including the center.
        :returns: None.
        """
        self.reader = reader
        self.engine = reader.engine
        self.history = self.engine.overview.history
        self.root = root
        self.cells = cells
        self.restricted = self.truncated = False
        self.nodes: dict[tuple[InstanceKey, int | None], GraphNode] = {
            (root.key, root.execution_id): GraphNode(self.describe_node(root))
        }
        self.conditions: list[dict[str, object]] = []

    @property
    def conditions_restricted(self) -> bool:
        """Check the selected attempt without conflating deeper masked neighbors.

        :returns: Whether any direct candidate of the center is restricted.
        """
        center = self.nodes[self.root.key, self.root.execution_id]
        return bool(center.fields.get("conditions_restricted"))

    def describe_node(
        self, item: TaskExecution, observed: CandidateObservation | None = None
    ) -> dict[str, object]:
        """Show only corrections later than the observed position.

        :param item: Execution with detail permission.
        :param observed: Candidate as seen by a downstream attempt.
        :returns: Historical state and separate subsequent correction metadata.
        """
        record = self.history.dispatches.get(item.execution_id)
        source = self.engine.versions[item.key][item.task_instance_version].source
        correction = (
            item.corrections[-1]
            if observed and len(item.corrections) > observed.correction_count
            else None
        )
        return dict(
            key=item.key,
            state=observed.state if observed else item.state,
            version=item.task_instance_version,
            execution_id=item.execution_id,
            execution_number=item.attempt,
            group=source.task_group_id if source else None,
            dispatched_at=record.at if record else None,
            corrected_state=correction.state if correction else None,
            corrected_at=correction.at if correction else None,
            masked=False,
            expandable=item.execution_id != self.root.execution_id,
        )

    def attach_parent(
        self,
        child: TaskExecution,
        key: InstanceKey,
        observed: CandidateObservation,
        used: bool,
        offset: int | None,
    ) -> dict[str, object] | None:
        """Authorize the original version before exposing either an edge or a count.

        :param child: Downstream attempt already present in the graph.
        :param key: Candidate identity from its frozen definition.
        :param observed: Original state, possibly missing at dispatch.
        :param used: Whether the child adopted this input.
        :param offset: Position within the selected condition list.
        :returns: Visible facts, or no detail when the candidate is restricted.
        """
        eid = observed.execution_id
        consumer = self.nodes[child.key, child.execution_id]
        visible = self.reader.permits_key(key, observed.version) and self.reader.permits_evidence(
            key, observed.version
        )
        if not visible:
            self.restricted = True
            consumer.fields["conditions_restricted"] = True
            if self.reader.is_temporary_task(key):
                return None
        fields: dict[str, object]
        if visible and eid is not None:
            fields = self.describe_node(self.engine.executions[eid], observed)
        else:
            eid = None
            fields = dict(
                key=key,
                state=observed.state,
                version=None,
                execution_id=None,
                execution_number=None,
                group=None,
                dispatched_at=None,
                masked=not visible,
                expandable=False,
            )
        if visible:
            fields["switching"] = observed.switching
        target = key, eid
        if target not in self.nodes and len(self.nodes) >= self.cells:
            self.truncated = True
        else:
            node = self.nodes.setdefault(target, GraphNode(fields.copy()))
            node.record_observation(observed.state, observed.switching and visible)
            if node.fields.get("varied") and eid != self.root.execution_id:
                node.fields["state"] = None
            edge = consumer.parents.setdefault(
                target,
                dict(
                    key=key,
                    execution_id=eid,
                    used=False,
                    offset=offset,
                    observed_state=observed.state,
                    switching=observed.switching and visible,
                ),
            )
            edge["used"] = edge["used"] or (used and visible)
        return fields if visible else None

    def visit_inputs(
        self, item: TaskExecution, observations: tuple[CandidateObservation, ...], adopted: bool
    ) -> None:
        """Attach direct candidates in pre-order and count duplicate leaves separately.

        :param item: Visible downstream execution.
        :param observations: Historical or current candidate observations.
        :param adopted: False for a manual bypass or an exploratory current check.
        :returns: None. Only the root contributes paginated condition rows.
        """
        spec = self.engine.versions[item.key][item.task_instance_version].spec
        if spec.depends is None:
            return
        trace = explain_conditions(spec.depends, iter(observations))
        root = item.execution_id == self.root.execution_id
        for i, (condition, used) in enumerate(trace.walk_conditions(adopted)):
            fields = condition.fields.copy()
            if condition.key is not None:
                assert condition.observation is not None
                details = self.attach_parent(
                    item, condition.key, condition.observation, used, i if root else None
                )
                if not details:
                    continue
                fields.update(details)
            if root:
                self.conditions.append(
                    dict(
                        fields,
                        path=condition.path,
                        verdict=condition.verdict,
                        used=used,
                        settled=condition.settled,
                        matched=condition.verdict == DependencyVerdict.SATISFIED,
                    )
                )

    def trace_ancestors(self) -> None:
        """Expand same-day candidates without introducing siblings from unrelated consumers.

        :returns: None. Cross-date endpoints remain navigation targets.
        """
        pending = deque([self.root.execution_id])
        queued = set(pending)
        while pending:
            eid = pending.popleft()
            item = self.engine.executions[eid]
            record = self.history.dispatches.get(eid)
            if record:
                self.visit_inputs(item, record.candidates, not item.manual_action)
                for key, parent in self.nodes[item.key, eid].parents:
                    if (
                        parent
                        and parent not in queued
                        and key.as_of_date == self.root.key.as_of_date
                    ):
                        queued.add(parent)
                        pending.append(parent)

    def trace_consumers(self) -> None:
        """Join only actual downstream users of the selected execution and its consumers.

        :returns: None. A subsequent rerun using different evidence never joins this path.
        """
        pending = deque([self.root.execution_id])
        queued = set(pending)
        consumers: dict[int, GraphNode] = {}
        while pending:
            upstream = pending.popleft()
            for eid in self.history.consumers.get(upstream, ()):
                if eid in consumers:
                    continue
                item = self.engine.executions[eid]
                task = self.engine.versions[item.key][item.task_instance_version]
                if not self.reader.permits_task(task, True):
                    continue
                target = item.key, eid
                if target not in self.nodes and len(self.nodes) >= self.cells:
                    self.truncated = True
                    break
                node = consumers[eid] = self.nodes.setdefault(target, GraphNode({}))
                node.fields.update(self.describe_node(item))
                node.fields.pop("switching", None)
                if item.key.as_of_date == self.root.key.as_of_date:
                    queued.add(eid)
                    pending.append(eid)

        # Read each visible consumer's inputs once. A full graph can still have
        # edges between visible attempts, including parents reached by a later path.
        for eid, node in consumers.items():
            for fact in self.engine.executions[eid].inputs:
                parent = fact.execution_id
                assert parent is not None
                if parent not in queued:
                    continue
                target = fact.key, parent
                self.nodes[target].record_observation(fact.state, False)
                node.parents[target] = dict(
                    key=fact.key,
                    execution_id=parent,
                    used=True,
                    offset=None,
                    observed_state=fact.state,
                    switching=False,
                )

    def export_nodes(self) -> list[dict[str, object]]:
        """Remove all offsets when a partial condition tree would reveal hidden branches.

        :returns: Public nodes with deduplicated edges.
        """
        return [
            dict(
                node.fields,
                parents=[
                    dict(edge, offset=None) if node.fields.get("conditions_restricted") else edge
                    for edge in node.parents.values()
                ],
            )
            for node in self.nodes.values()
        ]
