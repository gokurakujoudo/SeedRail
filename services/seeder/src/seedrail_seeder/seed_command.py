"""Run a single preview or publish one validated Seed file for explicit import."""

import asyncio
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from lclang.lang import define_frame
from lclang.workflow import (
    ExecutionStatus,
    ExecutionStatusManager,
    TaskContext,
    WorkflowExecutionContext,
    define_task,
    define_variable,
    define_workflow,
)
from seedrail_contracts.seed_batches import encode_batch

from .request_arguments import build_parser, parse_parameters
from .task_templates import preview_seed
from .template_inputs import SeedRequest


@dataclass(frozen=True, kw_only=True)
class SeedDocument:
    """Carry a validated document to the publication step.

    :param text: Complete JSON with normalized task definitions.
    :param output: Destination file or None for standard output.
    """

    text: str
    output: Path | None


async def prepare_seed_task_func(
    context: TaskContext, args: SeedRequest, status_mgr: ExecutionStatusManager
) -> SeedDocument:
    """Resolve all expressions before creating any output file.

    :param context: Current workflow invocation.
    :param args: Validated request and optional destination.
    :param status_mgr: Workflow-owned status recorder.
    :returns: Complete document for the delivery step.
    :raises ValueError: The template, request or task graph is invalid.
    """
    batch = await preview_seed(args)
    if args.output and args.template.resolve() == args.output.resolve():
        raise ValueError(
            f"Choose a different output file to preserve the template at {args.template}."
        )
    return SeedDocument(text=encode_batch(batch), output=args.output)


async def publish_seed_task_func(
    context: TaskContext, args: SeedDocument, status_mgr: ExecutionStatusManager
) -> SeedDocument:
    """Publish a file by renaming a closed sibling, or write a preview to stdout.

    :param context: Current workflow invocation.
    :param args: Validated text and intended destination.
    :param status_mgr: Workflow-owned status recorder.
    :returns: The published document. Failed writes leave no partial destination.
    :raises OSError: The output cannot be written or replaced.
    """
    if args.output is None:
        sys.stdout.write(args.text)
        return args
    stream = NamedTemporaryFile(
        "w", encoding="utf-8", newline="\n", dir=args.output.parent, delete=False
    )
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(args.text)
        temp.replace(args.output)
    finally:
        temp.unlink(missing_ok=True)
    return args


seed_request = define_variable[SeedRequest]("seed_request")
seed_document = define_variable[SeedDocument]("seed_document")
prepare_seed_task = define_task(
    "prepare_seed",
    "Validate the group and render tasks",
    task_action=prepare_seed_task_func,
    args_mapping=seed_request.quote,
    outputs_mapping=seed_document.quote,
)
publish_seed_task = define_task(
    "publish_seed",
    "Deliver the seed document",
    task_action=publish_seed_task_func,
    args_mapping=seed_document.quote,
)
seed_workflow = define_workflow(
    "Prepare one business date",
    define_task("seed_group", "Seed a task group", children=(prepare_seed_task, publish_seed_task)),
)


async def run_workflow(request: SeedRequest) -> int:
    """Execute the two stages with a fresh frame and check the final status.

    :param request: CLI request and delivery mode.
    :returns: Zero on complete delivery, one if either stage failed.
    :raises Exception: The workflow cannot initialize or close its resources.
    """
    async with define_frame(preset={"seed_request": request}) as frame:
        result = await seed_workflow.execute(
            WorkflowExecutionContext(
                request.output is None,
                request.as_of_date,
                False,
                logging.getLogger("seedrail.seeder"),
                frame,
            )
        )
    if result.execution_status.status != ExecutionStatus.SUCCESS:
        print(
            f"Could not seed {request.template} for {request.as_of_date}. Check the failed step above.",
            file=sys.stderr,
        )
        return 1
    return 0


def run_command(argv: list[str] | None = None) -> int:
    """Parse a single invocation and propagate validation or publication failures.

    :param argv: Arguments without the executable name, defaulting to process arguments.
    :returns: Zero for success and one for an invalid request or failed export.
    :raises SystemExit: Help was requested or the command syntax is invalid.
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return asyncio.run(
            run_workflow(
                SeedRequest(
                    template=args.template,
                    as_of_date=args.as_of_date,
                    parameters=parse_parameters(args.param),
                    output=args.output,
                )
            )
        )
    except Exception as exc:
        print(f"Cannot seed {args.template} for {args.as_of_date}. {exc}", file=sys.stderr)
        return 1
