"""Read both runs of one limit check before changing its registered definition."""

import asyncio
import os
import socket
import subprocess
from functools import partial
from pathlib import Path
from unittest.mock import patch

import pytest
import uvicorn
from browser_evidence import show_forms
from integration.test_release_recovery import CHECK, DAY, close_portfolio
from local_previews import open_evaluator
from release_examples import close_times
from rpc_scenarios import WireFaults, run_scenario
from seedrail_management.config import preview_runner
from seedrail_management.identity.access_store import DeskIdentity
from seedrail_management.monitor.management_service import ManagementService


def test_browser_replay(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Check browser navigation in the same journal as the approval and replacement.

    :param tmp_path: Private journals, command logs and browser evidence.
    :param capsys: Publish observations only after the replacement and dispatch checks pass.
    :returns: None.
    :raises AssertionError: Reading history changes the scheduled work or the original evidence.
    """
    with (
        open_evaluator() as transport,
        patch.object(preview_runner, "invoke_interpreter", transport),
        close_times(),
    ):
        scenario = partial(close_portfolio, inspect=inspect_history)
        asyncio.run(run_scenario(tmp_path, scenario))
    show_forms(tmp_path, capsys, "replay-original", "replay-current")


async def inspect_history(
    wire: WireFaults, service: ManagementService, first: int, second: int
) -> None:
    """Serve the operator's existing records on a private browser origin.

    :param wire: Same Scheduler and Worker that recorded both successful runs.
    :param service: Existing Management service with both receipts and the approved definition.
    :param first: Original check used to release the NAV publication.
    :param second: Same-version rerun after the stricter main was activated.
    :returns: None.
    :raises OSError: Unable to open the local listener or launch the browser.
    :raises subprocess.SubprocessError: The browser detected a wrong target or timed out.
    """
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        accounts = service.sessions
        config = accounts.config.model_copy(update={"port": port})
        accounts.set_password("operator", "LimitReview2026", reset=False)
        accounts.replace_grants(
            DeskIdentity(principal="operator", rights=frozenset({"task_execute"}))
        )
        server = uvicorn.Server(
            uvicorn.Config(
                service.app,
                host="127.0.0.1",
                port=port,
                lifespan="off",
                log_level="warning",
                access_log=False,
                log_config=None,
            )
        )
        listener.listen()
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(server.serve(sockets=[listener]))
            try:
                script = Path("browser/tests/browser_replay.mjs").resolve()
                with (
                    patch.object(accounts, "config", config),
                    patch.object(accounts, "cookie_prefix", f"seedrail_{port}_"),
                ):
                    await asyncio.to_thread(
                        subprocess.run,
                        [
                            "node",
                            str(script),
                            f"http://127.0.0.1:{port}/",
                            CHECK.task_instance_id,
                            DAY,
                            str(first),
                            str(second),
                        ],
                        cwd=wire.root,
                        env={**os.environ, "PLAYWRIGHT_BROWSERS_PATH": str(wire.root)},
                        check=True,
                        timeout=90,
                    )
            finally:
                server.should_exit = True
