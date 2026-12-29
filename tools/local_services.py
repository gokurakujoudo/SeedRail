"""Start one local SeedRail deployment and stop only its drained, owned hosts."""

import asyncio
import json
import socket
import sqlite3
import subprocess
import sys
import time
from contextlib import closing, nullcontext
from pathlib import Path

import httpx
from lclang.cli import CliContext, CliEntrance, CliResult, ParameterDoc, cli, scan_commands
from seedrail_contracts import rpc_messages
from seedrail_contracts.rpc_transport import send_message
from seedrail_scheduler.rpc.maintenance_routes import MaintenanceRequest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from host_ownership import (
    MODULES,
    DeploymentSettings,
    HostOwner,
    check_lock,
    hold_lock,
    hold_worker_journal,
    inspect_hosts,
    inspect_worker,
    load_deployment,
)

ROOT = ParameterDoc("root", str, True, "Private directory containing the four service JSON files.")


def check_port(port: int) -> bool:
    """Probe one loopback port without sending a credential.

    :param port: Configured service port.
    :returns: Whether a listener accepted a connection.
    """
    with socket.socket() as sock:
        sock.settimeout(0.2)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def verify_hosts(config: DeploymentSettings, owners: dict[str, HostOwner]) -> None:
    """Check the original live set before changing any host.

    :param config: Validated deployment.
    :param owners: Each launch expected to be alive.
    :returns: None if all identities and shutdown states still match.
    :raises RuntimeError: A service is missing, changed or stopping.
    """
    if inspect_hosts(config) != owners:
        raise RuntimeError(f"Service ownership changed. Inspect the deployment at {config.root}.")


async def launch_service(config: DeploymentSettings, role: str) -> HostOwner:
    """Detach a service with its own log and wait until startup completes.

    :param config: Validated deployment.
    :param role: Service name.
    :returns: The new launch bound to this specific child process.
    :raises OSError: Process creation or log access failed.
    :raises RuntimeError: Service startup failed or timed out.
    """
    root, port = config.root, config.ports[role]
    paths = [
        str(Path(__file__).resolve().parent),
        str(Path(rpc_messages.__file__).resolve().parents[1]),
    ]
    boot = (
        f"import sys\nsys.path[:0]={paths!r}\nfrom host_ownership import run_host\n"
        f"raise SystemExit(run_host({role!r}, {config.digest!r}))"
    )
    log = root / (role + ".log")
    with log.open("ab") as stream:
        child = subprocess.Popen(
            [sys.executable, "-IB", "-c", boot],
            cwd=root,
            creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=subprocess.STDOUT,
        )
    deadline = time.monotonic() + 90
    while child.poll() is None and time.monotonic() < deadline:
        if check_port(port):
            owner = inspect_hosts(config).get(role)
            if owner and child.pid in (owner.pid, owner.parent_pid):
                return owner
        await asyncio.sleep(0.15)
    raise RuntimeError(
        f"Cannot confirm {role} on port {port}. Inspect {log}. Other hosts remain running."
    )


async def stop_service(config: DeploymentSettings, owners: dict[str, HostOwner], role: str) -> None:
    """Request graceful shutdown from one launch and verify its lock and port.

    :param config: Validated deployment.
    :param owners: Current live hosts. Remove the target only after a confirmed stop.
    :param role: Service name.
    :returns: None when the owning host has closed.
    :raises OSError: The owner marker is unavailable.
    :raises RuntimeError: The host did not confirm shutdown.
    """
    root, port = config.root, config.ports[role]
    verify_hosts(config, owners)
    marker = owners[role].locate_marker(root)
    marker.touch(exist_ok=False)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if not check_lock(root / (role + ".host.lock")) and not check_port(port):
            del owners[role]
            return
        await asyncio.sleep(0.15)
    raise RuntimeError(f"Cannot confirm shutdown of {role}. Check port {port} and {root}.")


async def start_scheduler(
    config: DeploymentSettings, owners: dict[str, HostOwner]
) -> dict[str, object]:
    """Bind a deployment to its first runtime before allowing any other host to start.

    :param config: Local deployment under the controller lock.
    :param owners: Verified live hosts, updated if the Scheduler starts.
    :returns: Live maintenance status for the verified database.
    :raises OSError: The original database or its identity record cannot be opened.
    :raises RuntimeError: A peer would reconnect to an unverified runtime.
    :raises sqlite3.Error: The existing service identity cannot be verified.
    :raises httpx.HTTPError: The Scheduler could not confirm its identity.
    """
    pin = config.root / "scheduler.source"
    database = (config.root / config.scheduler.database).resolve()
    expected = pin.read_text(encoding="ascii") if pin.exists() else None
    if expected is None and owners.keys() - {"scheduler"}:
        raise RuntimeError(f"Missing {pin}. Verify the original deployment before restarting.")
    if expected is not None and not database.is_file():
        raise RuntimeError(
            f"Cannot find {database}. Restore the original Scheduler database before restarting."
        )
    # Keep the original Windows file open until the new host confirms its identity.
    with database.open("rb") if expected is not None else nullcontext():
        if expected is not None:
            with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
                row = db.execute("SELECT source FROM service_identity").fetchone()
            if row != (expected,):
                raise RuntimeError(
                    f"Runtime at {database} differs from {pin}. Restore the original database."
                )
        if "scheduler" not in owners:
            verify_hosts(config, owners)
            owners["scheduler"] = await launch_service(config, "scheduler")
        verify_hosts(config, owners)
        async with httpx.AsyncClient(trust_env=False) as client:
            status = (await send_message(client, config.peer, "maintenance")).json()
        if expected is None:
            with pin.open("x", encoding="ascii") as stream:
                stream.write(status["source"])
        elif status["source"] != expected:
            raise RuntimeError(f"Scheduler on port {config.peer.port} differs from {pin}.")
        return status


@cli.command(
    "start",
    "Start missing local services without changing the dispatch policy.",
    parameter_docs=(ROOT,),
)
async def start_services(context: CliContext) -> CliResult:
    """Claim one local deployment, preserving live services after a partial failure.

    :param context: Parsed root and preview switch.
    :returns: Service startup result.
    :raises Exception: The deployment or startup check failed.
    """
    root = Path(str(await context.frame.get("root"))).resolve()
    config = load_deployment(root)
    if context.raw_params.overrides.keys() - {"root"}:
        return CliResult.fail("Start accepts only the deployment root.")
    if context.dryrun:
        return CliResult.success(f"Validated service configuration in {root}.")
    with hold_lock(root / "deployment.lock"):
        owners = inspect_hosts(config)
        pending = [role for role in MODULES if role not in owners]
        if not pending or any(check_port(config.ports[role]) for role in pending):
            return CliResult.fail(f"Services already running or ports occupied. Check {root}.")
        with hold_worker_journal(config):
            status = await start_scheduler(config, owners)
            for role in pending:
                if role in owners:
                    continue
                verify_hosts(config, owners)
                owners[role] = await launch_service(config, role)
            verify_hosts(config, owners)
        return CliResult.success(
            f"Started {pending}. Runtime {status['source']}, paused={status['paused']}."
        )


@cli.command(
    "stop",
    "Stop this deployment only after an explicit pause and a successful drain.",
    parameter_docs=(
        ROOT,
        ParameterDoc("source", str, True, "Verified Scheduler runtime ID."),
        ParameterDoc("frame", int, True, "Effective pause frame."),
    ),
)
async def stop_services(context: CliContext) -> CliResult:
    """Fence shutdown against an intervening resume and never stop an unknown Worker.

    :param context: Parsed deployment directory and expected maintenance window.
    :returns: Native status, including blockers when the drain is incomplete.
    :raises Exception: Ownership, identity, service or database checks failed.
    """
    root = Path(str(await context.frame.get("root"))).resolve()
    config = load_deployment(root)
    if context.raw_params.overrides.keys() - {"root", "source", "frame"}:
        return CliResult.fail("Stop accepts only the deployment root, source and pause frame.")
    request = MaintenanceRequest.model_validate(
        dict(
            action="wait",
            source=await context.frame.get("source"),
            frame=int(str(await context.frame.get("frame"))),
        )
    )
    if context.dryrun:
        return CliResult.success(
            f"Would verify the pause at frame {request.frame} before shutdown."
        )
    with hold_lock(root / "deployment.lock"):
        owners = inspect_hosts(config)
        if owners.keys() != MODULES.keys():
            return CliResult.fail(
                f"Cannot verify all service owners at {root}. Check the original deployment."
            )
        async with httpx.AsyncClient(trust_env=False) as client:
            status = (await send_message(client, config.peer, "maintenance", request)).json()
        if not status["drained"]:
            return CliResult.fail("Outstanding Worker records. " + json.dumps(status))
        observed = status["workers"][config.worker.name]
        identity = (observed["store_id"], observed["boot"])
        if inspect_worker(config) != identity:
            return CliResult.fail(f"Worker identity differs from the deployment at {root}.")
        path = (root / config.scheduler.database).resolve()
        url = path.as_uri() + "?mode=ro"
        with closing(sqlite3.connect(url, uri=True)) as db:
            if db.execute("SELECT source FROM service_identity").fetchone() != (request.source,):
                return CliResult.fail(f"Scheduler identity differs from the database at {path}.")
        await stop_service(config, owners, "scheduler")
        # A concurrent resume can win before the Scheduler closes. Never stop the Worker then.
        with hold_lock(Path(str(path) + ".lock")), closing(sqlite3.connect(url, uri=True)) as db:
            row = db.execute("""SELECT source,revision,json_extract(payload,'$.maintenance.paused')
                FROM runtime_log,service_identity WHERE kind='frame'
                AND json_extract(payload,'$.maintenance.frame') IS NOT NULL
                ORDER BY revision DESC LIMIT 1""").fetchone()
            if row != (request.source, request.frame, 1):
                return CliResult.fail(
                    "The maintenance window changed. Worker and Management remain running."
                )
            if inspect_worker(config) != identity:
                return CliResult.fail(
                    "Worker identity changed. Worker and Management remain running."
                )
            for role in ("worker", "management"):
                await stop_service(config, owners, role)
        return CliResult.success(f"Stopped all services in {root}. Dispatch remains paused.")


if __name__ == "__main__":
    group = scan_commands(
        sys.modules[__name__], "seedrail_local", "Manage a local SeedRail deployment."
    )
    raise SystemExit(
        asyncio.run(CliEntrance(group, version="0.0.14").run([sys.executable, *sys.argv]))
    )
