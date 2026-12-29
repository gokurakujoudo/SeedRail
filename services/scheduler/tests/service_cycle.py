"""Run a service command until its first background pass completes."""

import asyncio
from collections.abc import Callable
from types import SimpleNamespace
from typing import Protocol
from unittest.mock import patch

import httpx
import uvicorn
from seedrail_contracts import rpc_transport


class ServiceHost(Protocol):
    """Describe the resources shared by the three loopback services."""

    client: httpx.AsyncClient

    async def run_cycle(self) -> None:
        """Run one pass of the service.

        :returns: None.
        """
        ...


def run_one_cycle[Host: ServiceHost](
    service: type[Host], command: Callable[[list[str]], int], args: list[str], port: int
) -> Host:
    """Start the real command and stop its listener after one complete cycle.

    :param service: Host class instantiated by the command.
    :param command: Native CLI entry point.
    :param args: Test-owned configuration arguments.
    :param port: Expected loopback port.
    :returns: The stopped host for service-specific assertions.
    """
    completed = asyncio.Event()
    hosts: list[Host] = []
    run_cycle = service.run_cycle

    async def serve_once(server: uvicorn.Server) -> None:
        """Announce readiness and keep the listener alive while the service works.

        :param server: Listener configured by the command.
        :returns: None.
        """
        assert (server.config.host, server.config.port) == ("127.0.0.1", port)
        server.started = True
        async with asyncio.timeout(5):
            await completed.wait()

    async def observe_cycle(host: Host) -> None:
        """Signal completion only after the host finishes its work.

        :param host: Live service instance.
        :returns: None.
        """
        assert not host.client.is_closed
        await run_cycle(host)
        hosts.append(host)
        completed.set()

    async def yield_control(delay: float) -> None:
        """Let the server task start or stop without waiting for a polling interval.

        :param delay: Requested polling interval.
        :returns: None.
        """
        assert delay > 0
        await asyncio.sleep(0)

    polling = SimpleNamespace(TaskGroup=asyncio.TaskGroup, sleep=yield_control)
    with (
        patch.object(rpc_transport, "asyncio", polling),
        patch.object(uvicorn.Server, "serve", serve_once),
        patch.object(service, "run_cycle", observe_cycle),
    ):
        assert command(args) == 0
    assert len(hosts) == 1 and hosts[0].client.is_closed
    return hosts[0]
