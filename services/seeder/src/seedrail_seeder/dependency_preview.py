"""Resolve candidate edges independently while the operator chooses tasks."""

from dataclasses import asdict
from typing import Any

from lclang.lang import Frame
from seedrail_contracts.dependency_order import iterate_targets

from .dependency_expressions import DependencyNode, read_condition
from .dependency_validation import check_siblings
from .group_references import ACTIVE_CALENDARS
from .task_templates import resolve_business_calendar, task_bindings
from .template_inputs import BoundTemplate


async def read_edges(
    bound: BoundTemplate, frame: Frame, field: str, name: str
) -> DependencyNode | None:
    """Retain independent operands when another group has no active calendar.

    :param bound: Group and current calendar observations.
    :param frame: Independent task frame.
    :param field: Fully qualified dependency expression.
    :param name: Local name for reporting an incomplete relationship.
    :returns: Known dependency candidates.
    :raises Exception: The dependency cannot be evaluated.
    """
    context = bound.request.context
    try:
        return read_condition(await frame.get(field))
    except Exception:
        if not context.unavailable:
            raise
        return await check_siblings(
            frame, bound.config.definitions[field].expression, context, name
        )


async def preview_edges(bound: BoundTemplate) -> dict[str, Any]:
    """Evaluate only dependency fields and their prerequisites for a single date.

    :param bound: Frozen active template with the proposed parameters.
    :returns: Dated parents by local name and tasks with incomplete dependencies.
    :raises ValueError: The group's business calendar is invalid.
    """
    calendar = await resolve_business_calendar(bound, bound.request.as_of_date)
    bound = bound.without_calendar()
    context = bound.request.context
    missing: list[str] = []
    parents: dict[str, list[dict[str, Any]]] = {}
    with ACTIVE_CALENDARS.set(context):
        for name in (*bound.group.tasks, "seeder"):
            field = "seeder.depends" if name == "seeder" else f"tasks.{name}.depends"
            parents[name] = []
            if field not in bound.config.definitions:
                continue
            context.unavailable.clear()
            try:
                bindings, _ = await task_bindings(bound, name, calendar)
                async with bound.config.to_frame(preset=bindings) as frame:
                    node = await read_edges(bound, frame, field, name)
                if node:
                    targets = set(iterate_targets(node.build_dependency()))
                    parents[name] = [
                        dict(asdict(key), as_of_date=str(key.as_of_date)) for key in sorted(targets)
                    ]
            except Exception:
                # Selection is advisory. Registration validates the chosen subset afresh.
                missing.append(name)
    return dict(
        group=bound.task_group_id,
        parameters=bound.values,
        parents=parents,
        incomplete=sorted({*missing, *(item["task"] for item in context.failures)}),
        calendar_sources=list(context.observations.values()),
    )
