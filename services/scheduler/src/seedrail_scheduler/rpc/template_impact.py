"""Trace an exact template ID through registered candidates and frozen dispatches."""

import json
from collections.abc import Iterator
from typing import Any

from seedrail_contracts.task_definitions import DependencyGroup, TaskDependency

from .runtime_access import RuntimeAccess
from .runtime_views import RuntimeViews


def walk_clauses(
    node: DependencyGroup | TaskDependency | None, path: str = ""
) -> Iterator[tuple[str, TaskDependency]]:
    """Describe each declared term separately, including repeated references.

    :param node: One registered dependency expression.
    :param path: Operator ancestry within a nested condition.
    :yields: Rule path and exact registered leaf.
    """
    if isinstance(node, DependencyGroup):
        label = str(node.rule) + (f"({node.n})" if node.n is not None else "")
        for part in node.children:
            yield from walk_clauses(part, (path + " / " + label) if path else label)
    elif node:
        yield path or "ALL", node


class ImpactRoutes:
    """Project business keys without exposing commands or ungranted operational data."""

    def __init__(self, view: RuntimeViews) -> None:
        """Attach to the scheduler serving this Management peer.

        :param view: Single writer view.
        :returns: None.
        """
        self.view = view

    async def read_impact(self, template: str, access: str) -> dict[str, Any]:
        """Return immutable historical evidence and pending candidates separately.

        :param template: Stable template identity, including removed task names.
        :param access: Authorized task detail roots from Management.
        :returns: Visible rows, live parent receipts and explicit scope limits.
        """
        roots = json.loads(access)
        engine = self.view.engine
        reader = RuntimeAccess(self.view, access)
        prefix = template + "("
        candidates: list[dict[str, Any]] = []
        evidence: list[dict[str, Any]] = []
        parents: list[dict[str, Any]] = []
        for key, versions in engine.versions.items():
            for task in versions:
                if not reader.permits_task(task, detail=True) or reader.is_temporary_task(key):
                    continue
                current = engine.tasks[key] is task
                source = task.source
                base = dict(key=key, version=task.task_instance_version)
                if current and task.active_id:
                    live = engine.executions[task.active_id]
                    if (
                        source
                        and task.spec.task_id == "seeder"
                        and not live.stop_reason
                        and key not in engine.switching
                    ):
                        parents.append(
                            dict(
                                **base,
                                submission=source.submission_id,
                                paused=task.state == "Paused",
                                group=source.task_group_id,
                                template=source.task_group_template_id,
                            )
                        )
                    if not live.dispatch_seq:
                        for condition, leaf in walk_clauses(task.spec.depends):
                            parent = engine.tasks.get(leaf.target)
                            if leaf.target.task_instance_id.startswith(prefix) and (
                                not parent or reader.permits_task(parent, detail=True)
                            ):
                                candidates.append(
                                    dict(
                                        **base,
                                        execution=live.execution_id,
                                        number=live.attempt,
                                        condition=condition,
                                        target=leaf.target,
                                        required=leaf.required,
                                    )
                                )
                for eid in task.attempts:
                    attempt = engine.executions[eid]
                    for fact in attempt.inputs:
                        if not fact.key.task_instance_id.startswith(prefix):
                            continue
                        if fact.task_instance_version is not None and not reader.permits_task(
                            engine.versions[fact.key][fact.task_instance_version], detail=True
                        ):
                            continue
                        evidence.append(
                            dict(
                                **base,
                                execution=eid,
                                number=attempt.attempt,
                                target=fact.key,
                                state=fact.state,
                                required=fact.required,
                                target_version=fact.task_instance_version,
                                target_number=self.view.describe_input(fact)["execution_number"],
                            )
                        )
        return self.view.stamp_view(
            candidates=candidates[:300],
            evidence=evidence[:300],
            parents=parents[:300],
            restricted="" not in roots["read_formal"],
            truncated=max(len(candidates), len(evidence), len(parents)) > 300,
        )
