"""Use an empty local Management service and independent configuration principals."""

from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
from management_examples import issue_header
from rpc_examples import make_configs
from seedrail_management.identity.access_store import AccessStore, ManagementSettings
from seedrail_management.monitor.management_service import ManagementService


@asynccontextmanager
async def open_market(root):
    """Open the same durable version library on each restart without a runtime.

    :param root: Test-owned directory for identities, versions and receipts.
    :yields: HTTP client and individual authorization headers.
    """
    config = ManagementSettings(
        port=8888, database=root / "desk.db", scheduler=make_configs(root)[2]
    )
    with AccessStore(config.database) as store:
        async with httpx.AsyncClient(trust_env=False) as backend:
            service = ManagementService(store, config, backend)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=service.app),
                base_url="http://market/v1/config/",
                headers=issue_header(
                    store, "alice", ["task_group_config_edit", "task_group_config_approval"]
                ),
            ) as desk:
                desk.bob = issue_header(
                    store, "bob", ["task_group_config_edit", "task_group_config_approval"]
                )
                desk.read = issue_header(store, "reader", ["task_group_config_view"])
                desk.ops = issue_header(store, "ops", ["task_view"])
                desk.admin = issue_header(
                    store, "supervisor", ["task_group_config_edit", "task_group_config_approval"]
                )
                desk.store = store
                desk.service = service
                yield desk


def make_change(template="pricing", **values):
    """Supply an independent request key for each intentional mutation.

    :param template: Stable business group identity.
    :param values: Operation-specific fields.
    :returns: Request body.
    """
    if "base" in values:
        values.setdefault("activate", True)
    return dict(template=template, request_id=uuid4().hex, **values)


async def send_action(desk, action, body=None, headers=None):
    """Require an accepted configuration request.

    :param desk: Local ASGI test client.
    :param action: Config operation.
    :param body: JSON fields.
    :param headers: Optional alternate principal.
    :returns: Decoded result.
    :raises httpx.HTTPStatusError: A business step was rejected.
    """
    return (await desk.post(action, json=body or {}, headers=headers)).raise_for_status().json()
