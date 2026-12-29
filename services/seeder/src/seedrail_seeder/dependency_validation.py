"""Validate independent branches of a dependency when a calendar is unavailable."""

from dataclasses import replace
from inspect import signature
from typing import cast

from lclang.lang import Frame, define_module, parse_expression, to_source
from lclang.lang.ast import (
    LclAstNode,
    LclAttribute,
    LclBinary,
    LclCall,
    LclConditional,
    LclFunction,
    LclKeywordArgument,
    LclName,
    LclPositionalArgument,
)
from seedrail_contracts.template_fields import DependencyTree

from .dependency_expressions import (
    DependencyNode,
    TaskReference,
    read_condition,
    resolve_requirement,
)
from .group_references import CalendarContext


async def evaluate_operand(frame: Frame, part: LclAstNode, context: CalendarContext) -> object:
    """Recheck a single operand without suppressing unrelated validation failures.

    :param frame: Task-local bindings.
    :param part: Prerequisite, selector or branch condition.
    :param context: Records any missing calendar touched by this operand.
    :returns: Evaluated value or None when a missing publication prevented evaluation.
    :raises Exception: An independent expression failed.
    """
    try:
        return await frame.evaluate(to_source(part))
    except Exception:
        if not context.unavailable:
            raise
        return None


async def check_siblings(
    frame: Frame,
    expression: LclAstNode,
    context: CalendarContext,
    task: str,
    *,
    owner: Frame | None = None,
    path: frozenset[str] = frozenset(),
) -> DependencyTree | None:
    """Retain known graph edges for cycle checks, never for registration.

    :param frame: Original field bindings, including the exact input date.
    :param expression: Expression that failed while requesting an upstream calendar.
    :param context: Calendar provenance and missing references for this simulation.
    :param task: Local task being validated.
    :param owner: Defining task frame shared by named rules and their callees.
    :param path: Named rules already entered on this branch.
    :returns: Reachable edges for cycle detection or no independently known edge.
    :raises ValueError: An independent operand or a threshold is invalid.
    :raises Exception: Evaluation failed for a reason other than an unavailable calendar.
    """
    missing = dict(context.unavailable)
    context.unavailable.clear()
    origin = owner or frame
    operands: tuple[LclAstNode, ...] = ()

    def check_recursion(name: str) -> None:
        """Stop a rule from returning to an ancestor during partial validation.

        :param name: Referenced alias or function.
        :returns: None.
        :raises ValueError: The reference re-enters a rule on this path.
        """
        if name in path:
            raise ValueError(f"Check recursive dependency rule {name} in task {task}.")

    current: LclAstNode | None = expression
    while isinstance(current, (LclConditional, LclName, LclAttribute)):
        if isinstance(current, LclConditional):
            condition = await evaluate_operand(frame, current.condition, context)
            if context.unavailable:
                # The missing calendar controls the choice. Neither path is certain.
                context.unavailable.clear()
                break
            current = current.when_true if condition else current.when_false
        else:
            name = to_source(current)
            check_recursion(name)
            path = path.union({name})
            current = frame.get_definition(name)
            frame = origin
    if isinstance(current, LclBinary) and current.operator in ("&", "|"):
        operands = current.children()
    elif isinstance(current, LclCall) and to_source(current.function) in (
        "at_least",
        "exactly",
    ):
        count, *parts = current.arguments
        threshold = await frame.evaluate(to_source(count.value))
        if (
            type(threshold) is not int
            or not 0 <= threshold <= len(parts)
            or not all(isinstance(arg, LclPositionalArgument) for arg in current.arguments)
        ):
            raise ValueError(f"Check the dependency threshold and arguments in task {task}.")
        operands = tuple(arg.value for arg in parts)
    elif isinstance(current, LclCall):
        name = to_source(current.function)
        rule = frame.get_definition(name)
        if isinstance(rule, LclFunction):
            check_recursion(name)
            # Let LCL bind positional, keyword and default values. If even the
            # arguments need a missing calendar, no branch of the body is known.
            names = [str(p.name) for p in rule.parameters]
            capture = replace(rule, body=parse_expression(f"[{', '.join(names)}]"))
            values = await evaluate_operand(frame, replace(current, function=capture), context)
            if not context.unavailable:
                bindings = dict(zip(names, cast(list[object], values), strict=True))
                context.unavailable.update(missing)
                async with origin.derive(define_module("dependency_rule", {}), bindings) as local:
                    return await check_siblings(
                        local, rule.body, context, task, owner=origin, path=path.union({name})
                    )
            missing.update(context.unavailable)
            context.unavailable.clear()
        target = await evaluate_operand(frame, current.function, context)
        if isinstance(target, TaskReference):
            # Bind syntax nodes to the real call signature without inventing a missing date.
            positions = [a.value for a in current.arguments if isinstance(a, LclPositionalArgument)]
            options = {
                str(a.name): a.value for a in current.arguments if isinstance(a, LclKeywordArgument)
            }
            signature(target).bind(*positions, **options)
            if "required" in options:
                resolve_requirement(await evaluate_operand(frame, options["required"], context))
        missing.update(context.unavailable)
        context.unavailable.clear()
    if not operands:
        context.failures.extend(
            dict(template=name, task=task, reason=reason) for name, reason in missing.items()
        )
        return None

    # Evaluate only the selected operands. Never invent a missing business date.
    known: list[DependencyNode] = []
    child: DependencyNode | None
    for part in operands:
        check_recursion(to_source(part))
        value = await evaluate_operand(frame, part, context)
        if context.unavailable:
            child = await check_siblings(frame, part, context, task, owner=origin, path=path)
        else:
            child = read_condition(value)
            if child is None:
                raise ValueError(f"Provide a task reference for each condition of {task}.")
        if child is not None:
            known.append(child)
    return DependencyTree(rule="ALL", children=known) if known else None
