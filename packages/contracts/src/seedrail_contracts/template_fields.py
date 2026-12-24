"""Normalize resolved command fields for formal and temporary definitions."""

from datetime import date, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .task_definitions import (
    DependencyGroup,
    DependencyRule,
    InstanceKey,
    TaskDependency,
    TaskSpec,
    TaskState,
)


class TemplateFields(BaseModel):
    """Reject misspelled fields and implicit conversions at the expression boundary."""

    model_config = ConfigDict(extra="forbid", strict=True)


class DependencyTarget(TemplateFields):
    """Describe the rendered logical identity and optional terminal condition."""

    task_instance_id: str
    as_of_date: date
    required: str | None = None

    def build_dependency(self) -> TaskDependency:
        """Freeze the upstream key without attaching an execution or version.

        :returns: Terminal condition resolved by the scheduler.
        :raises ValueError: The identity or requested state is invalid.
        """
        return TaskDependency(
            InstanceKey(self.task_instance_id, self.as_of_date),
            TaskState(self.required) if self.required is not None else None,
        )


class DependencyTree(TemplateFields):
    """Preserve the user's branch order for deterministic dependency evidence."""

    rule: str
    children: list[DependencyTarget | DependencyTree]
    n: int | None = None

    def build_dependency(self) -> DependencyGroup:
        """Resolve all nested conditions without consulting runtime state.

        :returns: Frozen threshold or boolean expression.
        :raises ValueError: A rule, threshold or nested condition is invalid.
        """
        return DependencyGroup(
            DependencyRule(self.rule),
            tuple(child.build_dependency() for child in self.children),
            self.n,
        )


class CommandFields(TemplateFields):
    """Validate evaluated task fields before publishing a scheduler definition."""

    argv: list[str] = Field(min_length=1)
    expected_exit_codes: list[int] | None = None
    initial_state: Literal["Initialized", "Paused"] = "Initialized"
    tags: list[str] = Field(default_factory=list[str])
    priority: int = 0
    not_before: datetime | None = None
    deadline: datetime | None = None
    retries: int = 0
    retry_delay: timedelta = timedelta()
    timeout: timedelta | None = None
    depends: DependencyTarget | DependencyTree | None = None
    env: dict[str, str] = Field(default_factory=dict[str, str])
    cwd: str | None = None

    def build_definition(self, key: InstanceKey, task_id: str, calendar: str) -> TaskSpec:
        """Copy mutable execution options into a normalized task definition.

        :param key: Rendered logical identity.
        :param task_id: Originating task section.
        :param calendar: Name of the calendar used during evaluation.
        :returns: Definition suitable for preview or explicit registration.
        :raises ValueError: The time window, dependency or execution policy is invalid.
        """
        return TaskSpec(
            key=key,
            task_id=task_id,
            business_calendar=calendar,
            skip_when=isinstance(self, TaskTemplate) and self.skip_when,
            argv=tuple(self.argv),
            expected_exit_codes=self.expected_exit_codes,
            initial_state=TaskState(self.initial_state),
            tags=frozenset(self.tags),
            priority=self.priority,
            not_before=self.not_before,
            deadline=self.deadline,
            retries=self.retries,
            retry_delay=self.retry_delay,
            timeout=self.timeout,
            depends=self.depends.build_dependency() if self.depends else None,
            env=tuple(self.env.items()),
            cwd=self.cwd,
        )


class TaskTemplate(CommandFields):
    """Validate the boolean skip decision for a formal task after LCL evaluation."""

    skip_when: bool = False
