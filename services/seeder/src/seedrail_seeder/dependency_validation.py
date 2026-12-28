"""Validate independent branches of a dependency when a calendar is unavailable."""

from lclang.lang import Frame, to_source
from lclang.lang.ast import LclAstNode, LclBinary, LclCall, LclPositionalArgument
from seedrail_contracts.template_fields import DependencyTree

from .dependency_expressions import DependencyNode, read_condition
from .group_references import CalendarContext


async def check_siblings(
    frame: Frame, expression: LclAstNode, context: CalendarContext, task: str
) -> DependencyTree | None:
    """Retain known graph edges for cycle checks, never for registration.

    :param frame: Original field bindings, including the exact input date.
    :param expression: Expression that failed while requesting an upstream calendar.
    :param context: Calendar provenance and missing references for this simulation.
    :param task: Local task being validated.
    :returns: Reachable edges for cycle detection or no independently known edge.
    :raises ValueError: An independent operand or a threshold is invalid.
    :raises Exception: Evaluation failed for a reason other than an unavailable calendar.
    """
    missing = dict(context.unavailable)
    context.unavailable.clear()
    operands: tuple[LclAstNode, ...] = ()
    if isinstance(expression, LclBinary) and expression.operator in ("&", "|"):
        operands = expression.children()
    elif isinstance(expression, LclCall) and to_source(expression.function) in (
        "at_least",
        "exactly",
    ):
        count, *parts = expression.arguments
        threshold = await frame.evaluate(to_source(count.value))
        if (
            type(threshold) is not int
            or not 0 <= threshold <= len(parts)
            or not all(isinstance(arg, LclPositionalArgument) for arg in expression.arguments)
        ):
            raise ValueError(f"Check the dependency threshold and arguments in task {task}.")
        operands = tuple(arg.value for arg in parts)
    if not operands:
        context.failures.extend(
            dict(template=name, task=task, reason=reason) for name, reason in missing.items()
        )
        return None

    # Only evaluate unconditional operands. Do not guess a result for a conditional or date.
    known: list[DependencyNode] = []
    for part in operands:
        try:
            value = await frame.evaluate(to_source(part))
        except Exception:
            if not context.unavailable:
                raise
            child = await check_siblings(frame, part, context, task)
        else:
            child = read_condition(value)
            if child is None:
                raise ValueError(f"Provide a task reference for each condition of {task}.")
        if child is not None:
            known.append(child)
    return DependencyTree(rule="ALL", children=known) if known else None
