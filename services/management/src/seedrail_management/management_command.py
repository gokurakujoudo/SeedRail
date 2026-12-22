"""Host the monitor and issue personal credentials from the local console."""

import asyncio
import sys
from pathlib import Path

import httpx
from lclang.cli import CliContext, CliEntrance, CliResult, ParameterDoc, cli, scan_commands
from seedrail_contracts.rpc_transport import serve_application

from .identity.access_store import AccessStore, DeskIdentity, ManagementSettings
from .monitor.management_service import ManagementService

CONFIG = ParameterDoc("config", str, True, "Private Management JSON settings.")


async def read_settings(context: CliContext) -> ManagementSettings:
    """Validate the service file for both local commands.

    :param context: Parsed command.
    :returns: Verified settings.
    :raises OSError: Cannot read the settings file.
    :raises ValueError: Invalid settings.
    """
    return ManagementSettings.model_validate_json(
        Path(str(await context.frame.get("config"))).read_bytes()
    )


@cli.command(
    "access",
    "Rotate or revoke a personal credential.",
    parameter_docs=(
        CONFIG,
        ParameterDoc("principal", str, True, "Stable user name."),
        ParameterDoc("rights", str, True, "Comma-separated grants or revoke."),
    ),
)
async def set_access(context: CliContext) -> CliResult:
    """Replace all grants and return a new token only to the issuing terminal.

    :param context: Local administrative invocation.
    :returns: Single issuance result or confirmation of revocation.
    :raises Exception: Invalid settings, identity or local journal.
    """
    settings = await read_settings(context)
    rights = str(await context.frame.get("rights"))
    user = DeskIdentity.model_validate(
        dict(
            principal=await context.frame.get("principal"),
            rights=[] if rights == "revoke" else rights.split(","),
        )
    )
    if context.dryrun:
        return CliResult.success(f"Would update access for {user.principal}.")
    with AccessStore(settings.database) as store:
        token = store.set_access(user)
    return CliResult.success(token or f"Revoked access for {user.principal}.")


@cli.command("serve", "Start the local Management API.", parameter_docs=(CONFIG,))
async def serve_management(context: CliContext) -> CliResult:
    """Serve authenticated loopback traffic and poll unresolved receipts.

    :param context: Local service invocation.
    :returns: Native CLI result after preview or shutdown.
    :raises Exception: Invalid settings, startup or database failure.
    """
    settings = await read_settings(context)
    if not context.dryrun:
        with AccessStore(settings.database) as store:
            async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
                monitor = ManagementService(store, settings, client)
                await serve_application(monitor.app, settings.port, monitor.run_cycle)
    return CliResult.success("")


def run_command(argv: list[str] | None = None) -> int:
    """Run Management through the shared command framework.

    :param argv: Optional arguments supplied by a local caller.
    :returns: Standard command exit status.
    :raises Exception: Unable to initialize the command framework.
    """
    group = scan_commands(
        sys.modules[__name__], "seedrail_management", "Manage SeedRail operations."
    )
    return asyncio.run(
        CliEntrance(group, version="0.0.6").run(
            [sys.executable, "seedrail-management.py", *(sys.argv[1:] if argv is None else argv)]
        )
    )
