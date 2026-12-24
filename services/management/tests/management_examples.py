"""Run Management against isolated in-process HTTP hosts with authentic credentials."""

from contextlib import asynccontextmanager

import httpx
from seedrail_management.identity.access_store import AccessStore, DeskIdentity, ManagementSettings
from seedrail_management.monitor.management_service import ManagementService


def issue_header(store, name, rights):
    """Rotate a desk credential.

    :param store: Local test journal.
    :param name: Desk principal.
    :param rights: Complete grants.
    :returns: Authorization header.
    """
    return {
        "Authorization": "Bearer " + store.set_access(DeskIdentity(principal=name, rights=rights))
    }


@asynccontextmanager
async def open_monitor(wire):
    """Create a local finance desk with two operators and a supervisor.

    :param wire: Private RPC transport.
    :yields: Authenticated client for an isolated desk.
    """
    config = ManagementSettings(
        database=wire.root / "monitor.db",
        port=8888,
        scheduler=wire.operator.model_copy(
            update={"token": wire.scheduler.config.management_token}
        ),
    )
    with AccessStore(config.database) as store:
        service = ManagementService(store, config, wire.client)
        rights = ["task_execute", "one_off_task_execute", "audit"]
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=service.app),
            base_url="http://monitor/v1/",
            headers=issue_header(store, "alice", rights),
        ) as desk:
            desk.admin = issue_header(
                store,
                "manager",
                [
                    "task_execute",
                    "one_off_task_execute",
                    "task_group_config_edit",
                    "task_group_config_approval",
                ],
            )
            desk.other = issue_header(store, "bob", ["task_execute"])
            desk.viewer = issue_header(store, "reader", ["task_view"])
            desk.service = service
            yield desk
