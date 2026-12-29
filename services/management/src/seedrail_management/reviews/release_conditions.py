"""Walk a frozen dependency tree without touching Scheduler state or dispatch evidence."""

from datetime import date
from typing import Any, Literal

from pydantic import Field
from seedrail_contracts.release_rules import (
    DependencyVerdict,
    judge_outcome,
    normal_exit,
    select_conditions,
)
from seedrail_contracts.rpc_messages import WireRecord
from seedrail_contracts.task_definitions import (
    TERMINAL_STATES,
    DependencyGroup,
    InstanceKey,
    TaskDependency,
    TaskSpec,
    TaskState,
)


class ReleaseTarget(WireRecord):
    """Identify one business instance in a frozen scenario.

    :param task_instance_id: Complete identity including group parameters.
    :param as_of_date: ISO business day without a timestamp.
    """

    task_instance_id: str = Field(min_length=1)
    as_of_date: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")

    def instance_key(self) -> InstanceKey:
        """Parse a calendar day without allowing Unix timestamp coercion.

        :returns: Exact identity for either side.
        :raises ValueError: The date or task instance is invalid.
        """
        return InstanceKey(self.task_instance_id, date.fromisoformat(self.as_of_date))


class ReleaseInput(ReleaseTarget):
    """Describe one hypothetical upstream result for an exact business key.

    :param task_instance_id: Instance identifier in the selected dependency tree.
    :param as_of_date: ISO business date of that instance.
    :param state: Effective state, including an explicit unsettled assumption.
    :param exception: Execution error with no usable normal exit.
    :param exit_code: Decimal text to preserve integers outside JavaScript's safe range.
    """

    state: TaskState | Literal["Unsettled"] | None = None
    exception: Literal["timeout", "startup", "logs"] | None = None
    exit_code: str | None = Field(default=None, pattern=r"^-?[0-9]+$", max_length=4300)

    def input_key(self) -> InstanceKey:
        """Require one interpretation per key before looking at either version.

        :returns: Validated upstream identity.
        :raises ValueError: The key or assumption is missing, ambiguous or invalid.
        """
        if sum(v is not None for v in (self.state, self.exception, self.exit_code)) != 1:
            raise ValueError("Choose one state, error or exit code per upstream task.")
        return self.instance_key()

    def resolve_result(
        self, upstream: TaskSpec | None
    ) -> tuple[TaskState | None, TaskState | None]:
        """Apply the selected side's policy only to an actual normal exit.

        :param upstream: Definition on this side, absent for an external reference.
        :returns: Assumed execution outcome and effective state.
        :raises ValueError: An external task needs an explicit state.
        """
        if self.state is not None:
            return None, None if self.state == "Unsettled" else TaskState(self.state)
        if upstream is None:
            raise ValueError("Choose a state for an external upstream task.")
        if self.exit_code is None:
            return TaskState.ERROR, TaskState.ERROR
        outcome = normal_exit(
            int(self.exit_code), upstream.expected_exit_codes, seeder=upstream.task_id == "seeder"
        )
        return outcome, outcome


def display_key(key: InstanceKey) -> dict[str, str]:
    """Keep the complete identity on every occurrence of a reference.

    :param key: Task definition or dependency identity.
    :returns: The same wire fields used in the request.
    """
    return dict(task_instance_id=key.task_instance_id, as_of_date=key.as_of_date.isoformat())


class ConditionTable:
    """Evaluate each occurrence while sharing assumptions by identity."""

    def __init__(
        self,
        definitions: dict[InstanceKey, TaskSpec],
        inputs: dict[InstanceKey, ReleaseInput],
        used: set[InstanceKey],
    ):
        """Start a separate table for one task on one side.

        :param definitions: Tasks present in this version and business day.
        :param inputs: User assumptions for the selected downstream task.
        :param used: Referenced inputs across the compared versions.
        :returns: None.
        """
        self.definitions = definitions
        self.inputs = inputs
        self.used = used
        self.rows: list[dict[str, Any]] = []

    def append_condition(
        self, expression: TaskDependency | DependencyGroup, path: list[int]
    ) -> dict[str, Any]:
        """List children in declaration order and count every branch separately.

        :param expression: One subtree of the saved condition.
        :param path: Zero-based positions from the root.
        :returns: Root row with no verdict until all assumptions in this subtree exist.
        :raises ValueError: An exit or exception was supplied for an external target.
        """
        row: dict[str, Any] = dict(path=path, rule="LEAF", n=None, verdict=None, settled=None)
        self.rows.append(row)
        if isinstance(expression, TaskDependency):
            key = expression.target
            row.update(
                target=display_key(key),
                required=expression.required,
                accepts=sorted(expression.get_outcomes()),
                local=key in self.definitions,
                outcome=None,
                effective_state=None,
            )
            if assumption := self.inputs.get(key):
                self.used.add(key)
                outcome, state = assumption.resolve_result(self.definitions.get(key))
                row.update(
                    outcome=outcome,
                    effective_state=state,
                    verdict=judge_outcome(expression, state),
                    settled=state in TERMINAL_STATES,
                )
            return row
        row.update(rule=expression.rule, n=expression.n)
        children = [
            self.append_condition(child, [*path, index])
            for index, child in enumerate(expression.children)
        ]
        verdicts: list[DependencyVerdict] = [
            child["verdict"] for child in children if child["verdict"] is not None
        ]
        if len(verdicts) == len(children):
            settled = all(child["settled"] for child in children)
            choice = select_conditions(expression, verdicts, settled)
            row.update(verdict=choice.verdict, settled=choice.settled)
        return row
