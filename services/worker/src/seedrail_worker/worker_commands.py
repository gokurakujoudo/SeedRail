"""Run a single reserved Process Wrapper through lclang.cli."""

import asyncio
import sys
from pathlib import Path

from lclang.cli import CliContext, CliEntrance, CliResult, ParameterDoc, cli, scan_commands

from .process_wrapper import run_wrapper


@cli.command(
    "wrap",
    "Supervise a command reserved by the local Worker.",
    parameter_docs=(ParameterDoc("ticket", str, True, "Execution ticket assigned by the Worker."),),
)
async def wrap_command(context: CliContext) -> CliResult:
    """Resolve a ticket without exposing command arguments on the Wrapper CLI.

    :param context: Framework-managed invocation.
    :returns: Native CLI status after recording the process result.
    :raises ValueError: The ticket is invalid or already claimed.
    :raises Exception: Binding or journal access failed.
    """
    ticket = str(await context.frame.get("ticket"))
    if context.dryrun:
        return CliResult.success(f"Would claim Worker ticket {ticket}.")
    run_wrapper(Path.cwd(), ticket)
    return CliResult.success("")


@cli.command(
    "serve",
    "Start the local Worker service.",
    parameter_docs=(ParameterDoc("config", str, True, "Private Worker JSON settings."),),
)
async def serve_worker(context: CliContext) -> CliResult:
    """Register with the Scheduler and serve local execution requests.

    :param context: Parsed lclang invocation.
    :returns: Native CLI result after preview or shutdown.
    :raises Exception: Configuration, ownership or service startup failed.
    """
    import httpx
    from seedrail_contracts.rpc_messages import WorkerSettings
    from seedrail_contracts.rpc_transport import serve_application

    from .local_worker import LocalWorker
    from .rpc.worker_service import WorkerService

    path = Path(str(await context.frame.get("config")))
    config = WorkerSettings.model_validate_json(path.read_bytes())
    if not context.dryrun:
        with LocalWorker(
            config.root, config.name, config.capacity, logs=config.logs, interval=config.interval
        ) as host:
            async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
                service = WorkerService(host, config, client)
                await serve_application(service.app, config.port, service.run_cycle)
    return CliResult.success("")


def run_command(argv: list[str] | None = None) -> int:
    """Enter the installed Worker command group.

    :param argv: Optional argument tail supplied by the local host.
    :returns: lclang exit status.
    :raises Exception: Command discovery or invocation failed.
    """
    group = scan_commands(sys.modules[__name__], "seedrail_worker", "Run SeedRail Worker commands.")
    return asyncio.run(
        CliEntrance(group, version="0.0.12").run(
            [sys.executable, "seedrail-worker.py", *(sys.argv[1:] if argv is None else argv)]
        )
    )
