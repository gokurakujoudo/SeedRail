"""Verify native commands can preview settings and run bounded services."""

from unittest.mock import patch

import httpx
from rpc_examples import make_configs, make_seed
from seedrail_contracts.seed_batches import encode_batch
from seedrail_scheduler.rpc.scheduler_service import SchedulerService
from seedrail_scheduler.rpc.service_command import run_command as start_scheduler
from seedrail_seeder.seed_command import run_command as start_seeder
from seedrail_worker.rpc.worker_service import WorkerService
from seedrail_worker.worker_commands import run_command as start_worker
from service_cycle import run_one_cycle


def test_service_commands(tmp_path, monkeypatch):
    """Run the production startup and shutdown path with a bounded server lifetime.

    :param tmp_path: Settings and disposable journals.
    :param monkeypatch: Use the test directory and capture the Seed request.
    :returns: None.
    """
    scheduler, worker, operator = make_configs(tmp_path)
    monkeypatch.chdir(tmp_path)
    for name, settings in (("scheduler", scheduler), ("worker", worker), ("operator", operator)):
        (tmp_path / (name + ".json")).write_text(settings.model_dump_json())
    (tmp_path / "prices.json").write_text(encode_batch(make_seed(tmp_path)), encoding="utf8")
    scheduler_args = ["serve", "-o", "config", "scheduler.json"]
    worker_args = ["serve", "-o", "config", "worker.json"]
    seed_args = [
        "submit",
        "-o",
        "config",
        "operator.json",
        "-o",
        "file",
        "prices.json",
        "-o",
        "submission",
        "quotes",
    ]
    for command, args in [
        (start_scheduler, scheduler_args),
        (start_worker, worker_args),
        (start_seeder, seed_args),
    ]:
        assert command([*args, "--dryrun"]) == 0
    assert not scheduler.database.exists() and not worker.root.exists()
    clock = run_one_cycle(SchedulerService, start_scheduler, scheduler_args, scheduler.port)
    assert clock.driver.last_cycle is not None
    # The Scheduler has stopped. Simulate a refused connection at the transport boundary.
    with patch.object(
        httpx.AsyncClient, "request", side_effect=httpx.ConnectError("Scheduler stopped")
    ) as register:
        host = run_one_cycle(WorkerService, start_worker, worker_args, worker.port)
    assert register.await_count == 1
    assert register.await_args.args == (
        "POST",
        f"http://127.0.0.1:{scheduler.port}/v1/workers/register",
    )
    assert host.lease is None and host.retry > 0
    assert scheduler.database.exists() and (worker.root / "worker.sqlite").exists()
    requests = []

    async def receive_seed(self, method, url, **options):
        """Observe the CLI request after validation.

        :param method: Transport operation.
        :param url: Loopback endpoint.
        :param options: Serialized command and credentials.
        :returns: An acknowledged response.
        """
        request = httpx.Request(method, url, **options)
        requests.append(request)
        return httpx.Response(200, json=[{"status": "added"}], request=request)

    monkeypatch.setattr(httpx.AsyncClient, "request", receive_seed)
    assert start_seeder(seed_args) == 0
    assert requests[0].url.params["submission_id"] == "quotes"
    assert b"business_calendar" not in requests[0].content
