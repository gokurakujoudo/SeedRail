"""Filter runtime facts before pagination and before traversing any dependency."""

import json
from collections import ChainMap
from dataclasses import replace
from datetime import date
from typing import Any

from seedrail_contracts.dependency_order import iterate_targets
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.task_definitions import SUCCESS_GROUP, InstanceKey, TaskState
from seedrail_scheduler.dependencies.dependency_evaluation import evaluate_dependencies
from seedrail_scheduler.domain.execution_records import DependencyVerdict, TaskInstance

from .repair_sources import observe_source
from .runtime_views import RuntimeViews


class RuntimeAccess:
    """Project only the visible part of a single committed runtime observation."""

    def __init__(self, view: RuntimeViews, access: str):
        """Decode verified Management scope roots.

        :param view: Scheduler snapshot reader.
        :param access: Internal folder lists supplied by the authenticated peer.
        :returns: None.
        """
        self.view = view
        self.engine = view.engine
        self.grants: dict[str, list[str]] = json.loads(access)
        self.cache: dict[InstanceKey, bool] = {}
        self.temporary: set[InstanceKey] | None = None

    def load_owners(self) -> None:
        """Read temporary task identities once before scanning the runtime.

        :returns: None. The cache belongs to this observation and principal.
        :raises sqlite3.Error: The ownership journal could not be read.
        """
        self.temporary = {
            InstanceKey(task, date.fromisoformat(day))
            for task, day in self.engine.operations.db.execute(
                "SELECT task, day FROM temporary_owners"
            )
        }

    def is_temporary_task(self, key: InstanceKey) -> bool:
        """Identify a private command once per observation.

        :param key: Registered logical task.
        :returns: True when an operator created the task as a one-off command.
        """
        if self.temporary is not None:
            return key in self.temporary
        if key not in self.cache:
            self.cache[key] = self.engine.operations.find_owner(key) is not None
        return self.cache[key]

    def permits_task(self, t: TaskInstance, detail: bool = False, write: bool = False) -> bool:
        """Check a version using its original ancestry.

        :param t: Task version.
        :param detail: Whether this request exposes execution details.
        :param write: Whether an operation is being offered.
        :returns: True when the registered task is in scope.
        """
        right = (
            ("one_off_task_execute" if write else "read_temporary")
            if self.is_temporary_task(t.spec.key)
            else ("task_execute" if write else "read_formal" if detail else "task_view")
        )
        return bool(set(self.grants[right]).intersection(t.source.scope if t.source else ("",)))

    def permits_key(self, key: InstanceKey, version: int | None = None) -> bool:
        """Check the version supporting an observed dependency.

        :param key: Logical target.
        :param version: Specific evidence version where known.
        :returns: Whether the target may be displayed.
        """
        target = self.engine.tasks.get(key)
        if not target:
            return "" in self.grants["task_view"]
        return self.permits_task(target if version is None else self.engine.versions[key][version])

    def permits_evidence(self, key: InstanceKey, version: int | None = None) -> bool:
        """Check detail rights against the version that supplied an observation.

        :param key: Candidate visible by name or referenced by an input.
        :param version: Frozen evidence version, or the current definition.
        :returns: True only for authorized execution detail, including unresolved keys at root.
        """
        task = self.engine.tasks.get(key)
        if task is None:
            return "" in self.grants["read_formal"]
        target = task if version is None else self.engine.versions[key][version]
        return self.permits_task(target, True)

    def permits_conditions(self, task: TaskInstance, eid: int) -> bool:
        """Authorize every candidate, including unused inputs, at its observed version.

        :param task: Definition ordering the dependency leaves.
        :param eid: Execution whose first dispatch fixes those versions.
        :returns: Whether the entire condition tree can be shown.
        """
        keys = iterate_targets(task.spec.depends)
        record = self.engine.overview.history.dispatches.get(eid)
        if not record:
            return all(self.permits_evidence(key) for key in keys)
        return all(
            self.permits_evidence(key, item.version)
            for key, item in zip(keys, record.candidates, strict=True)
        )

    def read_task(self, t: TaskInstance, *, detail: bool = False) -> dict[str, Any]:
        """Remove unrelated inputs and protected details.

        :param t: Current runtime task.
        :param detail: Whether the caller requested the individual task view.
        :returns: Status or authorized detail.
        :raises ProtocolError: The task is outside the selected scope.
        """
        if not self.permits_task(t):
            raise ProtocolError("unknown_instance", 404)
        write = self.permits_task(t, write=True)
        full = self.permits_task(t, True)
        row: dict[str, Any] = self.view.read_instance(t, controls=detail and write and full)
        if "" not in self.grants["task_view"]:
            row["workers"] = []
        row["can_recover"] = write and t.spec.task_id != "seeder" and row["owner"] is None
        if not write:
            row["actions"] = []
        if not full:
            for field in (
                "dependencies",
                "decision",
                "deadline",
                "retry_at",
                "not_before",
                "expected_exit_codes",
                "timeout",
                "outcome",
            ):
                row[field] = None
            row.update(workers=[], inputs=[], tags=[], reason=t.state, priority=None, limited=True)
            row.update(active_id=None, latest_id=None, correction_count=None)
        else:
            if not self.permits_conditions(t, t.attempts[-1]) or any(
                not self.permits_evidence(e.key, e.task_instance_version)
                for e in (*row["inputs"], *(t.decision.evidence if t.decision else ()))
            ):
                row.update(dependencies=None, decision=None, inputs=[], restricted=True)
                if row["reason"] != "switching":
                    row["reason"] = "restricted_dependency"
            row["inputs"] = [self.view.describe_input(fact) for fact in row["inputs"]]
            if "mark_as_success" in row["actions"] or "abolish" in row["actions"]:
                row["release_candidates"] = self.list_releases(t)
        return row

    def read_attempt(self, eid: int) -> dict[str, Any]:
        """Join an attempt to the exact frozen command and authorized evidence.

        :param eid: Scheduler attempt number.
        :returns: Original runtime definition and sanitized trace.
        :raises ProtocolError: The requested attempt is not visible.
        """
        row: dict[str, Any] = self.view.read_execution(eid)
        attempt = self.engine.executions[eid]
        task = self.engine.versions[attempt.key][attempt.task_instance_version]
        if not self.permits_task(task, True):
            raise ProtocolError("unknown_execution", 404)
        if not self.permits_key(attempt.key):
            row["instance_state"] = None
        inputs = row["inputs"]
        row["inputs"] = [
            self.view.describe_input(f)
            for f in inputs
            if self.permits_evidence(f.key, f.task_instance_version)
        ]
        row["restricted"] = len(inputs) != len(row["inputs"])
        spec, source = task.spec, task.source
        temporary = self.is_temporary_task(spec.key)
        first = self.engine.executions[task.attempts[0]]
        row["version_created_at"] = first.queued_at
        row["version_origin"] = (
            "priority"
            if task.registered_priority is not None
            else "temporary"
            if temporary
            else "history"
            if task.historical
            else "seed"
        )
        row["dispatch_priority"] = self.engine.priority_overrides.get(eid, spec.priority)
        priorities = dict(
            priority=spec.priority, registered_priority=task.get_registered_spec().priority
        )
        if temporary or not source:
            row["priority_summary"] = priorities
        else:
            row["restricted"] = row["restricted"] or not self.permits_conditions(task, eid)
            submission = source.submission_id
            if not (submission or "").startswith("desk."):
                # Offline receipt names are private. Preserve numeric inputs for an exact new form.
                submission = None
                row["parameter_literals"] = {
                    k: json.dumps(v) for k, v in source.parameters if type(v) in (int, float)
                }
            row["definition"] = dict(
                depends=None if row["restricted"] else spec.depends,
                template=source.task_group_template_id,
                group=source.task_group_id,
                version=source.template if submission else "offline",
                parameters=dict(source.parameters),
                task_id=spec.task_id,
                not_before=spec.not_before,
                deadline=attempt.deadline_override or spec.deadline,
                registered_deadline=spec.deadline,
                timeout=spec.timeout,
                **priorities,
                tags=sorted(spec.tags),
                retries=spec.retries,
                retry_delay=spec.retry_delay,
                initial_state=spec.initial_state,
                skip_when=spec.skip_when,
                expected_exit_codes=spec.expected_exit_codes,
                argv=None if spec.task_id == "seeder" else spec.argv,
                scope=source.scope,
                submission=submission,
            )
            if self.permits_task(task, write=True) and set(source.scope).intersection(
                self.grants["one_off_task_execute"]
            ):
                observation = observe_source(self.engine, eid, source.scope)
                if observation:
                    row["repair"], row["repair_blocked"] = observation
                    row["repair_timeout"] = (
                        spec.timeout.total_seconds() if spec.timeout is not None else None
                    )
        link_id = self.engine.versions[spec.key][0].attempts[0] if temporary else eid
        row["repair_links"] = self.list_repairs(link_id)
        return row

    def list_repairs(self, eid: int) -> list[dict[str, Any]]:
        """Return linked attempt identities without copying command arguments.

        :param eid: Selected formal attempt or first attempt of a one-off command.
        :returns: Only references with detail access on the other side of the link.
        """
        links: list[dict[str, Any]] = []
        for (linked,) in self.engine.operations.db.execute(
            "SELECT formal_id FROM repair_links WHERE temporary_id=? "
            "UNION ALL SELECT temporary_id FROM repair_links WHERE formal_id=?",
            (eid, eid),
        ):
            attempt = self.engine.executions[linked]
            task = self.engine.versions[attempt.key][attempt.task_instance_version]
            if self.permits_task(task, True) and self.permits_key(attempt.key):
                links.append(
                    dict(
                        key=attempt.key,
                        execution_id=linked,
                        execution_number=attempt.attempt,
                        version=attempt.task_instance_version,
                        state=attempt.state,
                    )
                )
        return links

    def list_releases(self, task: TaskInstance) -> list[InstanceKey]:
        """Preview branches that the proposed correction would newly satisfy.

        :param task: Observable upstream with an available correction.
        :returns: Visible undispatched downstream candidates, without reserving capacity.
        """
        key = task.spec.key
        state = TaskState.ABOLISHED if task.state in SUCCESS_GROUP else TaskState.MANUALLY_SUCCEEDED
        tasks = self.engine.tasks
        simulated = ChainMap({key: replace(task, state=state)}, tasks)
        switching = self.engine.switching
        result: list[InstanceKey] = []
        for child in sorted(self.engine.graph.downstream.get(key, ())):
            target = tasks[child]
            if (
                child in switching
                or not self.permits_key(child)
                or target.state not in (TaskState.WAIT_TIME, TaskState.WAIT_DEPENDENCY)
            ):
                continue
            condition = target.spec.depends
            if (
                evaluate_dependencies(condition, tasks, switching).verdict
                != DependencyVerdict.SATISFIED
                and evaluate_dependencies(condition, simulated, switching).verdict
                == DependencyVerdict.SATISFIED
            ):
                result.append(child)
        return result
