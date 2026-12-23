"""Build a private production line and two isolated research accounts."""

import os
import shutil
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from management_examples import issue_header
from rpc_examples import make_configs
from scenarios.template_scenario import ROLLOVER
from seedrail_management.identity.access_store import AccessStore, GitSettings, ManagementSettings
from seedrail_management.monitor.management_service import ManagementService

PRICES = "groups/本地 行情.lclcfg"


def run_local(root, *args):
    """Execute a local Git operation without machine-specific author settings.

    :param root: Test repository.
    :param args: Literal arguments.
    :returns: Git output.
    :raises subprocess.CalledProcessError: Git rejected the operation.
    """
    return subprocess.check_output(
        [
            shutil.which("git"),
            "-c",
            "user.name=Analyst",
            "-c",
            "user.email=test@example.invalid",
            *args,
        ],
        cwd=root,
        env=dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1"),
        timeout=12,
    )


def create_market(root):
    """Create one market and an independent non-configuration file.

    :param root: Test directory.
    :returns: Host settings with a real Git binary.
    """
    repo = root / "组合 A"
    (repo / "groups").mkdir(parents=True)
    (repo / PRICES).write_bytes(ROLLOVER.encode())
    (repo / "README").write_bytes(b"retained")
    run_local(repo, "init", "-b", "main")
    run_local(repo, "add", ".")
    run_local(repo, "commit", "-m", "Friday market")
    return GitSettings(config_repo=repo, executable=Path(shutil.which("git")))


@asynccontextmanager
async def open_market(root, settings):
    """Use personal credentials and no Scheduler or Worker.

    :param root: Management home.
    :param settings: Independent repository settings.
    :yields: Authenticated HTTP client.
    """
    config = ManagementSettings(
        port=8888, database=root / "desk.db", scheduler=make_configs(root)[2], git=settings
    )
    with AccessStore(config.database) as store:
        async with httpx.AsyncClient(trust_env=False) as backend:
            service = ManagementService(store, config, backend)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=service.app),
                base_url="http://market/v1/config/",
                headers=issue_header(store, "alice", ["config_edit"]),
            ) as desk:
                desk.bob = issue_header(store, "bob", ["config_edit"])
                desk.read = issue_header(store, "reader", ["config_view"])
                desk.ops = issue_header(store, "ops", ["view"])
                desk.store = store
                yield desk
