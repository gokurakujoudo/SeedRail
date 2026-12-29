"""Project comparable release policies from already authorized task definitions."""

import json
from typing import Any

from pydantic import BaseModel, Field, StrictBool, StrictInt, TypeAdapter, field_validator
from seedrail_contracts.release_rules import normal_exit
from seedrail_contracts.rpc_messages import WireRecord
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    InstanceKey,
    TaskDependency,
    TaskSpec,
    TaskState,
)

from .release_conditions import ConditionTable, ReleaseInput, ReleaseTarget, display_key

INTERPRETER = "0.0.15"
MAX_EFFECT_BYTES = 8 * 1024 * 1024


class ReleaseQuery(WireRecord):
    """Select a saved scenario, optionally applying assumptions to a downstream task.

    :param pr: Proposal number.
    :param revision: Submitted round number.
    :param scenario_id: Formal attempt and index, or a server-issued trial ID.
    :param task_id: Local downstream name shared by the compared versions.
    :param downstream: Full business key, required when a name denotes different instances.
    :param inputs: At most one assumption per referenced business key.
    """

    pr: int = Field(strict=True, ge=1, lt=2**63)
    revision: int = Field(strict=True, ge=1, lt=2**63)
    scenario_id: str = Field(min_length=1, max_length=96)
    task_id: str | None = Field(default=None, min_length=1)
    downstream: ReleaseTarget | None = None
    inputs: tuple[ReleaseInput, ...] = ()


class SavedRule(BaseModel):
    """Read only fields that can affect the release explanation.

    :param task_id: Local task name.
    :param key: Frozen business identity.
    :param initial_state: State requested for the first attempt.
    :param skip_when: Whether to skip that first attempt.
    :param expected_exit_codes: Explicit policy, including a known null policy.
    :param depends: Visible condition, including its declared status spelling.
    :param restricted: Scheduler withheld one or more dependency targets.
    """

    task_id: str = Field(min_length=1)
    key: InstanceKey
    initial_state: TaskState
    skip_when: StrictBool
    expected_exit_codes: list[StrictInt] | None
    depends: TaskDependency | DependencyGroup | None
    restricted: StrictBool = False

    @field_validator("depends", mode="before")
    @classmethod
    def require_evidence(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        """Reject missing archived requirements before the contract supplies defaults.

        :param value: Saved condition in the preview's JSON format.
        :returns: The unchanged tree, including explicitly saved null requirements.
        :raises ValueError: A leaf lacks its original requirement.
        :raises KeyError: A group lacks its children.
        :raises TypeError: A saved node has the wrong structure.
        """
        pending = [value] if value is not None else []
        while pending:
            node = pending.pop()
            if "target" in node:
                if "required" not in node:
                    raise ValueError("The original upstream requirement is unavailable.")
            else:
                pending.extend(node["children"])
        return value

    def task_policy(self) -> TaskSpec:
        """Apply the contract's normalization to the minimum visible definition.

        :returns: Policy without command, working directory or environment.
        :raises ValueError: A saved rule lacks a valid initial state or Seeder policy.
        """
        policy = TaskSpec(
            task_id=self.task_id,
            key=self.key,
            initial_state=self.initial_state,
            skip_when=self.skip_when,
            expected_exit_codes=self.expected_exit_codes,
            depends=None if self.restricted else self.depends,
        )
        if policy.task_id == "seeder":
            normal_exit(0, policy.expected_exit_codes, seeder=True)
        return policy


_RULES = TypeAdapter(list[SavedRule])


def unavailable_side(reason: str) -> dict[str, Any]:
    """Distinguish unavailable material from a completed or waiting condition.

    :param reason: Stable code for this side.
    :returns: A side without any fabricated task count or result.
    """
    return dict(
        format_version=1,
        interpreter=INTERPRETER,
        available=False,
        reason=reason,
        tasks=[],
        verdict=None,
        settled=None,
    )


def explain_side(
    policies: list[TaskSpec],
    hidden: set[InstanceKey],
    task_id: str | None,
    inputs: dict[InstanceKey, ReleaseInput],
    used: set[InstanceKey],
    downstream: InstanceKey | None = None,
) -> dict[str, Any]:
    """Explain one snapshot using only upstream policies in that snapshot.

    :param policies: Known task definitions in their original order.
    :param hidden: Keys with a redacted dependency tree.
    :param task_id: Optional downstream selection.
    :param inputs: Assumptions shared across both versions.
    :param used: Input keys actually referenced by the selection.
    :param downstream: Optional restriction to the exact selected instance.
    :returns: Visible rules and the selected downstream verdict, when known.
    :raises ValueError: An external task received an exit code or execution exception.
    """
    definitions = {task.key: task for task in policies}
    if len(definitions) != len(policies) or len({t.task_id for t in policies}) != len(policies):
        return unavailable_side("incomplete_snapshot")
    side = unavailable_side("missing_task")
    side.update(available=True, reason="missing_task" if task_id else None)
    for index, task in enumerate(policies):
        seeder = task.task_id == "seeder"
        codes = task.expected_exit_codes
        selected = task.task_id == task_id and (downstream is None or downstream == task.key)
        table = ConditionTable(definitions, inputs if selected else {}, used)
        if task.depends:
            table.append_condition(task.depends, [])
        restricted = task.key in hidden
        side["tasks"].append(
            dict(
                task_id=task.task_id,
                index=index,
                key=display_key(task.key),
                seeder=seeder,
                initial_state=task.initial_state,
                skip_when=task.skip_when,
                allowed=[str(code) for code in codes] if codes else None,
                examples={
                    str(code): normal_exit(code, codes, seeder=seeder) for code in (0, 2, 3, 99)
                },
                restricted=restricted,
                conditions=table.rows,
            )
        )
        if selected:
            if not table.rows:
                side["reason"] = "restricted" if restricted else "no_dependencies"
            else:
                root = table.rows[0]
                side.update(
                    verdict=root["verdict"],
                    settled=root["settled"],
                    reason="missing_input" if root["verdict"] is None else None,
                )
    if len(json.dumps(side, ensure_ascii=False).encode()) > MAX_EFFECT_BYTES:
        return unavailable_side("too_large")
    return side


def describe_report(
    report: dict[str, Any],
    task_id: str | None = None,
    inputs: dict[InstanceKey, ReleaseInput] | None = None,
    used: set[InstanceKey] | None = None,
    downstream: InstanceKey | None = None,
) -> dict[str, Any]:
    """Explain a single preview without changing its review or confirmation data.

    :param report: A saved result or an authorized single-template preview.
    :param task_id: Optional downstream task.
    :param inputs: Hypothetical results keyed by exact identity and date.
    :param used: Caller-owned set of referenced assumptions.
    :param downstream: Full instance identity chosen by the reviewer.
    :returns: Rules or a specific reason why they are unavailable.
    :raises ValueError: The caller supplied an invalid assumption.
    """
    if report.get("skipped"):
        return unavailable_side("skipped")
    if "error" in report:
        return unavailable_side(report["error"])
    if report.get("enabled") is False:
        return unavailable_side("disabled")
    if "preview" not in report:
        return unavailable_side("identifier_only")
    try:
        rules = _RULES.validate_python(report["preview"]["tasks"])
        policies = [rule.task_policy() for rule in rules]
    except KeyError, TypeError, ValueError:
        return unavailable_side("incomplete_snapshot")
    hidden = {rule.key for rule in rules if rule.restricted}
    return explain_side(
        policies, hidden, task_id, inputs or {}, used if used is not None else set(), downstream
    )


def explain_pair(query: ReleaseQuery, pair: dict[str, Any]) -> dict[str, Any]:
    """Compare immutable sides and reject inputs unrelated to the selected task.

    :param query: Scenario reference and optional trial assumptions.
    :param pair: Authorized saved review sample.
    :returns: Comparable policies and independent verdicts for the selected task.
    :raises ValueError: The selection or an assumption is invalid for the saved definitions.
    """
    inputs = {item.input_key(): item for item in query.inputs}
    if len(inputs) != len(query.inputs):
        raise ValueError("Provide each upstream result only once.")
    used: set[InstanceKey] = set()
    target = query.downstream.instance_key() if query.downstream else None
    sides = {
        name: describe_report(
            pair.get(name) or dict(error="incomplete_snapshot"), query.task_id, inputs, used, target
        )
        for name in ("before", "after")
    }
    if used != inputs.keys():
        raise ValueError("Choose an upstream task and date referenced by the downstream task.")
    candidates = [
        task["key"]
        for side in sides.values()
        for task in side["tasks"]
        if task["task_id"] == query.task_id
    ]
    if target is not None:
        if display_key(target) not in candidates:
            raise ValueError("Choose a downstream instance from this scenario.")
    elif query.task_id and (not candidates or candidates[0] != candidates[-1]):
        raise ValueError("Choose a unique downstream task and day from this scenario.")
    return dict(
        format_version=1,
        interpreter=INTERPRETER,
        **query.model_dump(exclude={"inputs"}),
        **sides,
    )


def history_effects(row: dict[str, Any]) -> dict[str, Any]:
    """Use only the visible definitions supplied by Scheduler for one comparison.

    :param row: Historical registration row after Scheduler access checks.
    :returns: Detached effects for the current and proposed versions.
    """
    key = dict(task_instance_id=row["task"], as_of_date=row["day"])
    return {
        name: describe_report(dict(preview=dict(tasks=[dict(row[name], key=key)])))
        if row.get(name)
        else unavailable_side("missing_task")
        for name in ("before", "after")
    }


def temporary_effects(spec: TaskSpec) -> dict[str, Any]:
    """Explain a one-off definition before its owner submits the preview.

    :param spec: Frozen preview already validated by the temporary-task route.
    :returns: Public release policy fields only.
    """
    return explain_side([spec], set(), None, {}, set())
