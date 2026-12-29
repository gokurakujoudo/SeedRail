"""Launch the single-writer Scheduler service with lclang.cli."""

import asyncio
import json
import math
import msvcrt
import sys
import time
from pathlib import Path

import httpx
from lclang.cli import CliContext, CliEntrance, CliResult, ParameterDoc, cli, scan_commands
from seedrail_contracts.rpc_messages import SchedulerSettings, ServiceAddress
from seedrail_contracts.rpc_transport import send_message, serve_application
from seedrail_scheduler.store.service_runtime import ServiceRuntime

from .inspection_command import inspect_local as inspect_local
from .maintenance_routes import MaintenanceRequest
from .scheduler_service import SchedulerService


@cli.command(
    "maintenance",
    "Inspect, pause or resume dispatch. A failed wait leaves dispatch paused.",
    parameter_docs=(
        ParameterDoc("config", str, True, "Local JSON with Scheduler port and maintenance token."),
        ParameterDoc("action", str, True, "Choose status, pause, wait or resume."),
        ParameterDoc("source", str, False, "Runtime ID from status. Required except for status."),
        ParameterDoc("frame", int, False, "Effective pause frame. Required for wait and resume."),
        ParameterDoc("timeout", float, False, "Seconds to wait for outstanding work. Default 30."),
    ),
)
async def control_maintenance(context: CliContext) -> CliResult:
    """Address one local Scheduler without opening its database or stopping processes.

    :param context: Parsed lclang arguments and preview flag.
    :returns: Native status and a JSON inventory or a diagnostic.
    :raises ValueError: Settings, intent or a response could not be decoded.
    :raises OSError: Cannot read local settings.
    :raises httpx.HTTPError: The Scheduler cannot be reached.
    """
    unknown = context.raw_params.overrides.keys() - {
        "config",
        "action",
        "source",
        "frame",
        "timeout",
    }
    timeout = float(str(await context.frame.get("timeout", "30")))
    if unknown or not math.isfinite(timeout) or timeout < 0:
        return CliResult.fail(
            f"Check the maintenance options {sorted(unknown)} and timeout {timeout}."
        )
    config = ServiceAddress.model_validate_json(
        Path(str(await context.frame.get("config"))).read_bytes()
    )
    command = MaintenanceRequest.model_validate(
        {
            "action": await context.frame.get("action"),
            "source": await context.frame.get("source", ""),
            "frame": int(str(await context.frame.get("frame", "0"))),
        }
    )
    if context.dryrun:
        return CliResult.success(
            f"Would request maintenance {command.action} on port {config.port}."
        )
    async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
        deadline = time.monotonic() + timeout
        while True:
            try:
                response = await send_message(
                    client, config, "maintenance", None if command.action == "status" else command
                )
            except httpx.HTTPStatusError as error:
                code = error.response.json().get("code", f"HTTP {error.response.status_code}")
                return CliResult.fail(f"Scheduler rejected maintenance {command.action}. {code}")
            status = response.json()
            if command.action != "wait" or status["drained"]:
                sys.stdout.write(json.dumps(status) + "\n")
                return CliResult.success("")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                sys.stdout.write(json.dumps(status) + "\n")
                return CliResult.fail(
                    "Maintenance timed out. Check the outstanding Worker records before shutdown."
                )
            await asyncio.sleep(min(0.25, remaining))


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
        CliEntrance(group, version="0.0.15").run(
            [sys.executable, "seedrail-scheduler.py", *(sys.argv[1:] if argv is None else argv)]
        )
    )
