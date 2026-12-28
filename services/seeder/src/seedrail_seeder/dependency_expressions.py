"""Build typed LCL dependencies and preserve declaration order when freezing them."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from typing import Self, cast

from lclang.lang import Frame
from lclang.utils import ScopedProxyFactory, ScopedProxyValue
from lclang.utils.calendar import BDCalendar
from seedrail_contracts.template_fields import DependencyTarget, DependencyTree, TaskTemplate


@dataclass(frozen=True)
class StateSelector:
    """Identify one state or family of acceptable task outcomes.

    :param name: Outcome or existing scheduler family identifier.
    :param members: Exact outcomes matched by the selector.
    """

    name: str
    members: tuple[str, ...] = ()


class SuccessSelector(StateSelector):
    """Expose successful completion and its two distinct origins."""

    Natural = StateSelector("Success")
    Manual = StateSelector("ManuallySucceeded")


class FailureSelector(StateSelector):
    """Expose business failures and other unsuccessful terminal outcomes."""

    ExitCode = StateSelector("Failure")
    Error = StateSelector("Error")
    Overdue = StateSelector("Overdue")
    Abolished = StateSelector("Abolished")


class OutcomeCatalog:
    """Provide selectable terminal conditions to dependency expressions."""

    Success = SuccessSelector("SuccessGroup", ("Success", "ManuallySucceeded"))
    Failure = FailureSelector("FailureGroup", ("Failure", "Error", "Overdue", "Abolished"))
    Cancelled = StateSelector("Cancelled")
    Skipped = StateSelector("Skipped")


def resolve_requirement(value: object) -> str | list[str] | None:
    """Expand parent selectors within a union without duplicating candidates.

    :param value: Omitted condition, a selector, or a nonempty list of selectors.
    :returns: Exact scheduler names or a single family name.
    :raises ValueError: An outcome is unknown, untyped or nonterminal.
    """
    if value is None or isinstance(value, StateSelector):
        return value.name if value else None
    if not isinstance(value, list) or not value:
        raise ValueError("Choose status.Success or a nonempty list of terminal status selectors.")
    members: dict[str, None] = {}
    for item in cast(list[object], value):
        if not isinstance(item, StateSelector):
            raise ValueError("Select a terminal status for each member of required.")
        members.update(dict.fromkeys(item.members or (item.name,)))
    return list(members)


_OMITTED = cast(date, object())
type DependencyNode = DependencyTarget | DependencyTree
type CalendarLookup = Callable[[], Awaitable[BDCalendar]]


@dataclass(frozen=True)
class DependencyExpression:
    """Keep a typed node until the containing task field is evaluated.

    :param node: Ordered scheduler condition.
    """

    node: DependencyNode

    def __and__(self, other: object) -> DependencyExpression:
        """Require both candidates, in source order.

        :param other: Right candidate.
        :returns: Conjunction retaining each operand.
        """
        return combine_terms("ALL", None, self, other)

    def __or__(self, other: object) -> DependencyExpression:
        """Allow either candidate in source order.

        :param other: Right candidate.
        :returns: Disjunction retaining each operand.
        """
        return combine_terms("ANY", None, self, other)

    def __bool__(self) -> bool:
        """Reject accidental boolean short circuiting of dependency references.

        :returns: No truth value.
        :raises ValueError: An expression attempted to discard a candidate.
        """
        raise ValueError("Use & or | to combine task references instead of Boolean operators.")


class ReferenceProxy(ScopedProxyValue):
    """Bind immutable host references using the public LCL lookup protocol."""

    def with_trace(self, trace: object) -> Self:
        """Reuse this immutable key when LCL attaches an expression trace.

        :param trace: LCL dependency callback. The requesting frame tracks field reads.
        :returns: This same date-bound host value.
        """
        return self


@dataclass(frozen=True)
class TaskReference(DependencyExpression, ReferenceProxy):
    """Bind a selectable upstream task to its default business date.

    :param node: The default leaf for this task.
    :param _frame: Calling frame for ordinary local field lookups.
    :param _calendar: Independent calendar resolver for another group's Seeder.
    """

    node: DependencyTarget
    _frame: Frame | None = None
    _calendar: CalendarLookup | None = None

    def __call__(
        self, *, as_of_date: date = _OMITTED, required: object = None
    ) -> DependencyExpression:
        """Override the target day or expected outcomes of one task.

        :param as_of_date: Upstream business day. Omit for same-day matching.
        :param required: Allowed terminal selectors.
        :returns: Single resolved target condition.
        :raises ValueError: The day or status requirement is invalid.
        """
        return DependencyExpression(
            DependencyTarget(
                task_instance_id=self.node.task_instance_id,
                as_of_date=self.node.as_of_date if as_of_date is _OMITTED else as_of_date,
                required=resolve_requirement(required),
            )
        )

    async def resolve_attribute(self, name: str, *, safe: bool, span: object) -> object:
        """Read local fields without exposing another group's configuration.

        :param name: Requested field segment.
        :param safe: Native optional lookup marker.
        :param span: Caller location retained by the interpreter.
        :returns: The selected field or business calendar.
        :raises AttributeError: The requested property is unavailable.
        """
        if self._frame and name in TaskTemplate.model_fields:
            return await self._frame.get(
                f"tasks.{self.node.task_instance_id.rsplit('.', 1)[1]}.{name}"
            )
        if name == "business_calendar" and self._calendar:
            return await self._calendar()
        raise AttributeError(name)


class LocalTasks(ScopedProxyFactory):
    """Allow tasks.name to identify the task alongside tasks.name.field bindings."""

    def __init__(self, group: str, day: date, names: tuple[str, ...]):
        """Capture exactly the tasks declared for this group.

        :param group: Canonical group ID.
        :param day: Current business day.
        :param names: Declared business task names.
        :returns: None.
        """
        self.group = group
        self.day = day
        self.names = names

    def bind_tasks(self, frame: Frame, path: tuple[str, ...]) -> object:
        """Bind a namespace for lclang's scoped proxy protocol.

        :param frame: Consumer's field reader.
        :param path: Qualified root requested by lclang.
        :returns: Namespace of task references including forward declarations.
        """
        from types import SimpleNamespace

        return SimpleNamespace(
            **{
                name: TaskReference(
                    DependencyTarget(task_instance_id=f"{self.group}.{name}", as_of_date=self.day),
                    frame,
                )
                for name in self.names
            }
        )

    bind = bind_tasks


def read_condition(value: object) -> DependencyNode | None:
    """Accept an optional dependency expression, excluding template dictionaries.

    :param value: Evaluated LCL field.
    :returns: Ordered condition or no dependency.
    :raises ValueError: An old dictionary or an unrelated scalar was supplied.
    """
    if value is None:
        return None
    if not isinstance(value, DependencyExpression):
        raise ValueError("Use tasks.name or groups.template(...).name in depends.")
    return value.node


def combine_terms(rule: str, count: int | None, *terms: object) -> DependencyExpression:
    """Preserve each term even when two calendar lookups yield the same instance.

    :param rule: Existing scheduler predicate.
    :param count: Threshold for counted conditions.
    :param terms: Individual task references or nested conditions.
    :returns: One group for this operator.
    :raises ValueError: The candidate list or threshold is invalid.
    """
    children: list[DependencyNode] = []
    for term in terms:
        if not isinstance(term, DependencyExpression):
            raise ValueError(f"Use task references as operands of {rule}.")
        children.append(term.node)
    return DependencyExpression(DependencyTree(rule=rule, n=count, children=children))
