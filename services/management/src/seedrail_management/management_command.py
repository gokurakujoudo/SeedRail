"""Host the monitor and issue personal credentials from the local console."""

import asyncio
import sys
from getpass import getpass
from pathlib import Path

import httpx
from lclang.cli import CliContext, CliEntrance, CliResult, ParameterDoc, cli, scan_commands
from seedrail_contracts.rpc_transport import serve_application

from .identity.access_store import AccessStore, DeskIdentity, ManagementSettings
from .identity.account_records import AccountRecords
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


def parse_grants(name: str, rights: str) -> DeskIdentity:
    """Decode root rights and right@folder entries from a CLI option.

    :param name: Account identifier.
    :param rights: Comma-separated permission names.
    :returns: Validated grants.
    :raises ValueError: A global permission was scoped or a grant was invalid.
    """
    folders: dict[str, list[str]] = {}
    for entry in rights.split(",") if rights else []:
        right, sep, key = entry.partition("@")
        if sep and (not key or right in {"admin", "audit"}):
            raise ValueError(
                f"Invalid folder grant {entry!r} for {name}. Grant audit globally. The built-in admin account cannot hold business grants."
            )
        folders.setdefault(key, []).append(right)
    return DeskIdentity.model_validate(
        dict(principal=name, rights=folders.pop("", []), folders=folders)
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
    """Issue a new token with replacement grants or revoke the token alone.

    :param context: Local administrative invocation.
    :returns: Single issuance result or confirmation of revocation.
    :raises Exception: Invalid settings, identity or local journal.
    """
    settings = await read_settings(context)
    rights = str(await context.frame.get("rights"))
    user = parse_grants(
        str(await context.frame.get("principal")), "" if rights == "revoke" else rights
    )
    if context.dryrun:
        return CliResult.success(f"Would update access for {user.principal}.")
    with AccessStore(settings.database) as store:
        token = store.set_access(user)
    return CliResult.success(token or f"Revoked access for {user.principal}.")


@cli.command(
    "account",
    "Manage account credentials or grants.",
    parameter_docs=(
        CONFIG,
        ParameterDoc("principal", str, True, "Permanent user name."),
        ParameterDoc("action", str, True, "password, disable, enable or grant."),
        ParameterDoc("rights", str, False, "Complete comma-separated grants for grant, or none."),
    ),
)
async def update_account(context: CliContext) -> CliResult:
    """Administer a local account without exposing secrets on the command line.

    :param context: Local administrator options.
    :returns: A sanitized result or dry-run preview.
    :raises Exception: Settings, storage or identity validation failed.
    """
    config = await read_settings(context)
    name = str(await context.frame.get("principal"))
    action = await context.frame.get("action")
    rights = await context.frame.get("rights", None)
    if action not in ("password", "disable", "enable", "grant") or (action == "grant") != bool(
        rights
    ):
        return CliResult.fail(
            "Choose password, enable, disable or grant. Only grant requires rights."
        )
    user = parse_grants(str(name), str(rights) if rights and rights != "none" else "")
    if context.dryrun:
        return CliResult.success(f"Would apply {action} to {name}.")
    with AccessStore(config.database) as store:
        accounts = AccountRecords(store, config)
        if action == "password":
            secret = getpass("Initial password (12 to 256 characters): ")
            if getpass("Repeat the password: ") != secret:
                return CliResult.fail(f"The passwords for {name} did not match.")
            accounts.set_password(name, secret)
        elif action == "grant":
            accounts.replace_grants(user)
        else:
            accounts.set_enabled(name, action == "enable")
    return CliResult.success(f"Applied {action} to {name}.")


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
        CliEntrance(group, version="0.0.12").run(
            [sys.executable, "seedrail-management.py", *(sys.argv[1:] if argv is None else argv)]
        )
    )
