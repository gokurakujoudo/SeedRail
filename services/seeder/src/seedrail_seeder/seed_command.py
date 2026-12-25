"""Run a single preview or publish one validated Seed file for explicit import."""

import asyncio
import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from lclang.cli import CliContext, CliEntrance, CliResult, ParameterDoc, cli, scan_commands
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

from .group_switch import read_switch
from .request_arguments import read_request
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
    identity, enabled = read_switch(args.template)
    if not enabled:
        return SeedDocument(
            text=f"Skipped group {identity} for {args.as_of_date}: disabled. No Seed file created.\n",
            output=None,
        )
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


@cli.command(
    "seed",
    "Preview a group or export JSON. Set --as-of YYYYMMDD and repeat -o parameters.NAME VALUE for group inputs.",
    parameter_docs=(
        ParameterDoc("template", str, True, "Trusted .lclcfg file containing one group template."),
        ParameterDoc(
            "output",
            str,
            False,
            "Optional Seed JSON destination. Omit or use --dryrun to preview on stdout.",
        ),
    ),
)
async def seed_group(context: CliContext) -> CliResult:
    """Adapt literal group overrides to the isolated preparation workflow.

    :param context: Invocation parsed and routed by the lclang CLI.
    :returns: Native success or failure after both workflow stages close.
    :raises Exception: Input binding or workflow initialization failed.
    """
    params = context.raw_params
    assert params.raw_argv is not None
    request = read_request(params.raw_argv[2 + len(params.command) :])
    async with define_frame(preset={"seed_request": request}) as frame:
        result = await seed_workflow.execute(
            WorkflowExecutionContext(
                request.output is None,
                request.as_of_date,
                params.verbose,
                context.logger,
                frame,
            )
        )
    if result.execution_status.status != ExecutionStatus.SUCCESS:
        return CliResult.fail(
            f"Could not seed {request.template} for {request.as_of_date}. Check the failed step above."
        )
    return CliResult.success("")


@cli.command(
    "submit",
    "Submit an exported Seed with a stable retry identifier.",
    parameter_docs=(
        ParameterDoc("config", str, True, "Scheduler address JSON file."),
        ParameterDoc("file", str, True, "Seed file."),
        ParameterDoc("submission", str, True, "Idempotency key for this submission."),
    ),
)
async def submit_seed(context: CliContext) -> CliResult:
    """Send validated definitions without evaluating the template again.

    :param context: Parsed invocation.
    :returns: Current registration receipts or a dry-run confirmation.
    :raises Exception: File validation, delivery or submission failed.
    """
    from urllib.parse import quote

    import httpx
    from seedrail_contracts.rpc_messages import SeedDocument, ServiceAddress
    from seedrail_contracts.rpc_transport import send_message
    from seedrail_contracts.seed_batches import read_batch

    config = ServiceAddress.model_validate_json(
        Path(str(await context.frame.get("config"))).read_bytes()
    )
    batch = read_batch(Path(str(await context.frame.get("file"))))
    submission = quote(str(await context.frame.get("submission")), safe="")
    if context.dryrun:
        return CliResult.success(f"Would submit {len(batch.tasks)} tasks.")
    async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
        response = await send_message(
            client, config, f"seeds?submission_id={submission}", SeedDocument(batch)
        )
        return CliResult.success(response.text)


@cli.command("advance", "Submit the next date of a managed Seeder series.")
async def advance_series(context: CliContext) -> CliResult:
    """Ask Management to resolve the registered template for this one target.

    :param context: Explicit business date passed by the scheduled command.
    :returns: Successful delivery or a failure for the Worker to report.
    :raises Exception: The local credential, endpoint or response is unavailable.
    """
    import os

    import httpx

    day = context.as_of_date.isoformat()
    if context.dryrun:
        return CliResult.success(f"Would advance the registered series to {day}.")
    port = int(os.environ["SEEDRAIL_MANAGEMENT_PORT"])
    headers = {"Authorization": "Bearer " + os.environ["SEEDRAIL_CONTINUATION"]}
    async with httpx.AsyncClient(timeout=90, trust_env=False) as client:
        reply = await client.post(
            f"http://127.0.0.1:{port}/v1/seeders/advance",
            headers=headers,
            json={"day": day, "execution": int(os.environ["SEEDRAIL_PARENT_EXECUTION"])},
        )
        reply.raise_for_status()
        status = reply.json()["status"]
        if status == "disabled":
            from lclang.cli.cli_models import CliResultStatus

            return CliResult(
                CliResultStatus.FAILURE_COVERED, f"Skipped {day}. The task group is inactive."
            )
        if status not in {"registered", "waiting"}:
            return CliResult.fail(f"Could not register {day}. Management reported {status}.")
        return CliResult.success(f"Seeder for {day}: {status}.")


def run_command(argv: list[str] | None = None) -> int:
    """Run the installed console entry through the lclang command group.

    :param argv: Command and options, defaulting to the process argument tail.
    :returns: Native lclang process status, zero only for successful commands.
    :raises Exception: Command discovery or CLI initialization failed.
    """
    group = scan_commands(
        sys.modules[__name__], "seedrail_seeder", "Create Seed files for explicit Scheduler import."
    )
    entrance = CliEntrance(group, version="0.0.12")
    # lclang expects a Python script label even for a Windows console launcher.
    return asyncio.run(
        entrance.run(
            [sys.executable, "seedrail-seeder.py", *(sys.argv[1:] if argv is None else argv)]
        )
    )
