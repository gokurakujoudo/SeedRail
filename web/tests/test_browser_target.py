"""Follow a live quote into its retry through the compiled monitor."""

import asyncio
import os
import socket
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
import uvicorn
from browser_evidence import show_forms
from rpc_scenarios import WireFaults, run_scenario
from seedrail_contracts.task_definitions import InstanceKey, TaskSpec
from seedrail_management.identity.access_store import AccessStore, DeskIdentity, ManagementSettings
from seedrail_management.identity.account_records import AccountRecords
from seedrail_management.monitor.management_service import ManagementService
from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted
from seedrail_scheduler.store.service_runtime import ServiceRuntime
from seedrail_worker.execution_store import save_report, write_store
from seedrail_worker.local_worker import LocalWorker
from seedrail_worker.wrapper_pool import reserve_ticket
from starlette.middleware.base import RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response
from target_examples import MINUTE, OPEN, QUOTE, prepare_auction

MISSED = InstanceKey("missed_prices.UK", OPEN.date())


def test_browser_target(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Check the selected execution, both confirmations and the scheduling journal.

    :param tmp_path: Test-owned journals, streams and evidence.
    :param capsys: Output channel for the cropped evidence.
    :returns: None.
    :raises AssertionError: A control changes another attempt or creates a duplicate.
    """
    with (
        patch("seedrail_scheduler.rpc.worker_sessions.datetime") as worker,
        patch("seedrail_scheduler.rpc.management_routes.datetime") as control,
        patch("seedrail_scheduler.rpc.recovery_routes.datetime") as recovery,
    ):
        worker.now.return_value = OPEN - MINUTE
        recovery.now.return_value = control.now.return_value = OPEN + 2 * MINUTE
        asyncio.run(run_scenario(tmp_path, exercise_targets))
    with ServiceRuntime(tmp_path / "scheduler.sqlite") as engine:
        assert engine.tasks[QUOTE].attempts == [41, 42]
        assert engine.executions[41].outcome == "Failure"
        assert engine.tasks[QUOTE].active_id == 42
        assert [run.execution_id for run in engine.list_bindings("market")] == [42]
        assert engine.versions[MISSED][0].attempts == [43]
        assert engine.tasks[MISSED].attempts == [44]
        assert engine.executions[43].dispatch_seq == 0
        assert engine.executions[43].outcome == "Overdue"
        assert engine.tasks[MISSED].active_id == 44
        assert engine.tasks[MISSED].spec.priority == 9000
        assert engine.executions[44].forced_rerun
        assert engine.executions[44].state == "Ready"
        assert engine.executions[44].dispatch_seq == 0
        assert engine.executions[45].state == "Paused"
        assert engine.operations.find_owner(engine.executions[45].key) == "repair"
        assert len(engine.executions) == 45 and len(engine.cascades) == 1
        assert engine.priority_overrides[1] == 6000
        assert engine.tasks[engine.executions[1].key].manual_revision == 1
    show_forms(
        tmp_path, capsys, "target", "target-narrow", "release-direct", "force", "forced", "wait"
    )


def stage_streams(engine: ServiceRuntime, host: LocalWorker) -> None:
    """Persist two distinct log files before the Scheduler hears about the exit.

    :param engine: The Friday pricing schedule.
    :param host: Real log storage without launching a quote vendor's command.
    :returns: None.
    :raises OSError: The Worker cannot store the streams.
    """
    prepare_auction(engine)
    started = OPEN - MINUTE / 2
    engine.commit_inputs(started, ExecutionStarted(41))
    order = engine.make_order(engine.executions[41])
    with write_store(host.root) as db:
        report = reserve_ticket(db, order, host.logs)
        folder = host.logs / report.ticket
        folder.mkdir(parents=True)
        (folder / "stdout").write_bytes("伦敦行情 · 标准输出".encode())
        (folder / "stderr").write_bytes(("伦敦行情 · 缺少收盘价\n" * 100).encode())
        result = report.model_copy(
            update=dict(
                accepted_at=OPEN - MINUTE,
                started_at=started,
                main_exit_at=OPEN,
                finished_at=OPEN,
                exit_code=2,
                reason="exit",
            )
        )
        save_report(db, result)


def deliver_exit(engine: ServiceRuntime) -> None:
    """Record the exit and let an unrelated quote expire before any dispatch.

    :param engine: Scheduler just before the 09:00 failure.
    :returns: None.
    :raises AssertionError: The next two executions differ from the browser fixture.
    """
    engine.commit_inputs(OPEN, ExecutionFinished(41, 2))
    engine.commit_inputs(
        OPEN + MINUTE,
        TaskSpec(
            MISSED,
            deadline=OPEN + MINUTE,
            retries=2,
            expected_exit_codes=(0,),
            tags=frozenset({"cold"}),
            argv=("check-expired.exe",),
        ),
    )
    engine.advance_before(OPEN + 2 * MINUTE)
    assert engine.tasks[QUOTE].active_id == 42
    assert engine.executions[43].state == "Overdue"


async def exercise_targets(wire: WireFaults, engine: ServiceRuntime, host: LocalWorker) -> None:
    """Serve the monitor over loopback and deliver 41's exit on the first stderr read.

    :param wire: Authenticated in-process transport to the Scheduler and Worker.
    :param engine: One market Worker and one durable journal.
    :param host: Local Worker owning both streams.
    :returns: None.
    :raises OSError: The server cannot reserve its private port.
    :raises subprocess.SubprocessError: A browser assertion fails or the browser stalls.
    """
    stage_streams(engine, host)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        config = ManagementSettings(
            port=port,
            database=wire.root / "desk.sqlite",
            scheduler=wire.operator.model_copy(
                update={"token": wire.scheduler.config.management_token}
            ),
        )
        with AccessStore(config.database) as store:
            accounts = AccountRecords(store, config)
            for name, right in (("operator", "task_execute"), ("repair", "one_off_task_execute")):
                accounts.set_password(name, "QuoteCheck2026", reset=False)
                accounts.replace_grants(DeskIdentity(principal=name, rights=frozenset({right})))
            service = ManagementService(store, config, wire.client)

            @service.app.middleware("http")
            async def on_stderr(request: Request, call_next: RequestResponseEndpoint) -> Response:
                """Synchronize the first poll with real access to the error stream.

                :param request: An ordinary browser request.
                :param call_next: Unmodified Management endpoint.
                :returns: Original response, including all authorization checks.
                """
                response = await call_next(request)
                if (
                    request.url.path == "/v1/executions/41/logs"
                    and request.query_params.get("stream") == "stderr"
                    and response.status_code == 200
                    and engine.tasks[QUOTE].active_id == 41
                ):
                    deliver_exit(engine)
                return response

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
                    script = Path("browser/tests/browser_target.mjs").resolve()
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
