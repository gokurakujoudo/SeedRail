"""Launch the single-writer Scheduler service with lclang.cli."""

import asyncio
import msvcrt
import sys
from pathlib import Path

import httpx
from lclang.cli import CliContext, CliEntrance, CliResult, ParameterDoc, cli, scan_commands
from seedrail_contracts.rpc_messages import SchedulerSettings
from seedrail_contracts.rpc_transport import serve_application
from seedrail_scheduler.store.service_runtime import ServiceRuntime

from .scheduler_service import SchedulerService


@cli.command(
    "serve",
    "Start a loopback Scheduler.",
    parameter_docs=(ParameterDoc("config", str, True, "Local JSON settings file."),),
)
async def serve_scheduler(context: CliContext) -> CliResult:
    """Run one process per database with an exclusive ownership lock.

    :param context: Parsed lclang invocation.
    :returns: Framework result at shutdown or after preview.
    :raises Exception: Configuration, ownership or service startup failed.
    """
    path = Path(str(await context.frame.get("config")))
    config = SchedulerSettings.model_validate_json(path.read_bytes())
    if not context.dryrun:
        with Path(str(config.database) + ".lock").open("a+b") as lock:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            with ServiceRuntime(config.database) as engine:
                async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
                    service = SchedulerService(engine, config, client)
                    await serve_application(service.app, config.port, service.run_cycle)
    return CliResult.success("")


def run_command(argv: list[str] | None = None) -> int:
    """Resolve all Scheduler options with the standard command group.

    :param argv: Optional argument tail for a local caller.
    :returns: Native CLI status.
    :raises Exception: Framework initialization failed.
    """
    group = scan_commands(sys.modules[__name__], "seedrail_scheduler", "Run SeedRail Scheduler.")
    return asyncio.run(
        CliEntrance(group, version="0.0.10").run(
            [sys.executable, "seedrail-scheduler.py", *(sys.argv[1:] if argv is None else argv)]
        )
    )
