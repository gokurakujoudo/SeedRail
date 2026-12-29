"""Review a month of valuations, then replace a live Friday and add Monday together."""

import asyncio
import os
import socket
import subprocess
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
import uvicorn
from browser_evidence import show_forms
from config_examples import make_change, send_action
from local_previews import open_evaluator
from management_examples import open_monitor
from rpc_scenarios import WireFaults, run_scenario
from scenarios.template_scenario import PRICING
from seedrail_contracts.seed_batches import ImportStatus
from seedrail_contracts.task_definitions import InstanceKey
from seedrail_management.config import preview_runner
from seedrail_management.identity.access_store import AccessStore, DeskIdentity, ManagementSettings
from seedrail_management.identity.account_records import AccountRecords
from seedrail_management.monitor.management_service import ManagementService
from seedrail_scheduler.domain.execution_records import ControlAction, ExecutionStarted, TaskControl
from seedrail_scheduler.store.service_runtime import ServiceRuntime
from seedrail_worker.local_worker import LocalWorker
from starlette.middleware.base import RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

OPEN = datetime(2026, 12, 11, 16, 50, tzinfo=UTC)
MINUTE = timedelta(minutes=1)
FRIDAY = InstanceKey('fund_nav("UK").calculate_nav', OPEN.date())
MONDAY = InstanceKey('fund_nav("UK").calculate_nav', date(2026, 12, 14))


def test_browser_history(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Keep the original dispatch until the Worker acknowledges the whole replacement.

    :param tmp_path: Private databases and browser evidence.
    :param capsys: Browser observations exported after the journal checks.
    :returns: None.
    :raises AssertionError: Preview writes a task or Monday starts before Friday stops.
    """
    with (
        open_evaluator() as transport,
        patch.object(preview_runner, "invoke_interpreter", transport),
        patch("seedrail_scheduler.rpc.worker_sessions.datetime") as worker,
        patch("seedrail_scheduler.rpc.seed_routes.datetime") as registration,
    ):
        worker.now.return_value = OPEN - MINUTE
        registration.now.return_value = OPEN
        asyncio.run(run_scenario(tmp_path, exercise_history))
    with ServiceRuntime(tmp_path / "scheduler.sqlite") as engine:
        assert engine.switching == {FRIDAY, MONDAY}
        assert set(engine.tasks) == {FRIDAY}
        assert engine.tasks[FRIDAY].active_id == 1
        assert set(engine.executions) == {1}
        assert [job.execution_id for job in engine.list_bindings("market")] == [1]
    show_forms(tmp_path, capsys, "month", "month-narrow", "stop", "stop-narrow", "stop-receipt")


async def register_friday(wire: WireFaults) -> None:
    """Publish the UK valuation and lock a ledger number beyond JavaScript's safe integers.

    :param wire: Test transport with an idle market Worker.
    :returns: None.
    :raises httpx.HTTPStatusError: Management rejects publication or the first registration.
    """
    source = PRICING.replace('"pricing"', '"fund_nav"').replace(
        "tasks.prices", "tasks.calculate_nav"
    )
    source += 'parameters.ledger.type: "int"\n'
    source += 'tasks.calculate_nav.initial_state: "Paused"\n'
    source += 'tasks.calculate_nav.not_before: at_time(as_of_date, "16:50+00:00")\n'
    async with open_monitor(wire) as desk:
        imported = await send_action(
            desk, "config/import", make_change("fund_nav", source=source), desk.admin
        )
        version = imported["version"]
        publication = make_change("fund_nav", head=version, active=True, sequence=0)
        await send_action(desk, "config/publish", publication, desk.admin)
        friday = make_change(
            "fund_nav",
            version=version,
            day=OPEN.date().isoformat(),
            parameters=dict(portfolio="UK", ledger=9007199254740993),
            include=False,
        )
        await send_action(desk, "seeders/run", friday)


async def exercise_history(wire: WireFaults, engine: ServiceRuntime, host: LocalWorker) -> None:
    """Dispatch Friday between two previews without waiting on a Worker process.

    :param wire: Private RPC services.
    :param engine: Live scheduling journal.
    :param host: Market Worker attached by the scenario.
    :returns: None.
    :raises AssertionError: A preview or confirmation mutates the wrong execution.
    :raises OSError: Unable to open the local listener or browser.
    :raises subprocess.SubprocessError: A browser assertion fails or the browser stalls.
    """
    await register_friday(wire)
    assert engine.executions[1].state == "Paused"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        config = ManagementSettings(
            port=port,
            database=wire.root / "monitor.db",
            scheduler=wire.operator.model_copy(
                update={"token": wire.scheduler.config.management_token}
            ),
        )
        with AccessStore(config.database) as store:
            accounts = AccountRecords(store, config)
            accounts.set_password("operator", "NavCheck2026", reset=False)
            accounts.replace_grants(
                DeskIdentity(principal="operator", rights=frozenset({"task_execute"}))
            )
            service = ManagementService(store, config, wire.client)
            requests = 0

            @service.app.middleware("http")
            async def start_friday(
                request: Request, call_next: RequestResponseEndpoint
            ) -> Response:
                """Start the old valuation when the operator narrows the range.

                :param request: Browser request to Management.
                :param call_next: Real Management endpoint.
                :returns: Unmodified response.
                :raises AssertionError: The month preview created an execution.
                """
                nonlocal requests
                if request.method != "POST" or request.url.path != "/v1/seeders/history":
                    return await call_next(request)
                requests += 1
                if requests == 2:
                    assert set(engine.tasks) == {FRIDAY} and not engine.switching
                    assert engine.executions[1].state == "Paused"
                    action = TaskControl(FRIDAY, ControlAction.MARK_AS_READY)
                    engine.commit_inputs(OPEN + MINUTE, action)
                    engine.commit_inputs(OPEN + 2 * MINUTE, ExecutionStarted(1))
                with patch("seedrail_scheduler.rpc.history_registration.datetime") as clock:
                    clock.now.return_value = OPEN if requests == 1 else OPEN + requests * 2 * MINUTE
                    return await call_next(request)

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
                    script = Path("browser/tests/browser_history.mjs").resolve()
                    await asyncio.to_thread(
                        subprocess.run,
                        ["node", str(script), f"http://127.0.0.1:{port}/"],
                        cwd=wire.root,
                        env={**os.environ, "PLAYWRIGHT_BROWSERS_PATH": str(wire.root)},
                        check=True,
                        timeout=90,
                    )
                finally:
                    server.should_exit = True
            assert requests == 3
            assert engine.current_frame.stop_requests == [1]
            assert engine.current_frame.occupied == {"market": 1}
            waiting = store.db.execute(
                "SELECT id,json_extract(info,'$.day') AS day,json_extract(info,'$.batch') AS batch "
                "FROM seed_runs WHERE status='waiting' ORDER BY day"
            ).fetchall()
            assert [row["day"] for row in waiting] == ["2026-12-11", "2026-12-14"]
            assert waiting[0]["batch"] and waiting[0]["batch"] == waiting[1]["batch"]
            for row in waiting:
                (receipt,) = engine.read_receipts("desk." + row["id"])
                assert receipt["status"] == ImportStatus.WAITING
