"""Keep failed Worker inventory writes from reopening a dispatch route."""

import asyncio
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from rpc_examples import make_configs, make_seed
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.seed_batches import encode_batch
from seedrail_scheduler.rpc.scheduler_service import SchedulerService
from seedrail_scheduler.store.service_runtime import ServiceRuntime
from seedrail_worker.local_worker import LocalWorker
from seedrail_worker.rpc.delivery_store import DeliveryStore


async def exercise_failed_heartbeat(root: Path, paused: bool) -> None:
    """Reject stale capacity after the journal rolls back an admission fault.

    :param root: Private Scheduler and Worker journals.
    :param paused: Whether maintenance already holds dispatch.
    :returns: None after checking the recovered binding and its replay.
    """
    settings, worker, _ = make_configs(root)
    config = settings.model_copy(update={"maintenance_token": "private-maintenance-key"})
    with (
        LocalWorker(worker.root, worker.name, 1) as host,
        ServiceRuntime(config.database) as runtime,
    ):
        store = DeliveryStore(host, worker)
        service = SchedulerService(runtime, config, None)
        driver = service.driver
        lease = driver.accept_pulse(store.read_inventory("")[0], True)
        driver.accept_pulse(store.read_inventory(lease.session)[0], False)
        assert runtime.workers[worker.name].online
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=service.app),
            base_url="http://127.0.0.1/v1/",
            headers={"Authorization": "Bearer " + config.maintenance_token},
        ) as client:
            if paused:
                response = await client.post(
                    "maintenance", json={"action": "pause", "source": runtime.source}
                )
                window = {"source": runtime.source, "frame": response.json()["frame"]}
                driver.accept_pulse(store.read_inventory(lease.session)[0], False)
                assert (await client.get("maintenance")).json()["drained"]
            (worker.root / "admission.flag").write_bytes(b"0")
            fault, _ = store.read_inventory(lease.session)
            assert fault.health.reason and not fault.health.available
            runtime._db.execute(
                """CREATE TEMP TRIGGER reject_offline BEFORE INSERT ON runtime_log
                WHEN new.kind='frame' BEGIN SELECT raise(ABORT,'disk full'); END"""
            )
            response = await client.post(
                "workers/heartbeat",
                headers={"Authorization": "Bearer " + worker.token},
                json=fault.model_dump(mode="json"),
            )
            assert response.status_code == 503
            with pytest.raises(sqlite3.IntegrityError, match="disk full"):
                runtime.submit_batch("prices", make_seed(root))
            runtime._db.execute("DROP TRIGGER reject_offline")
            if paused:
                wait = await client.post("maintenance", json=window | {"action": "wait"})
                state = wait.json()
                node = state["workers"][worker.name]
                assert node["blocked"] and not node["clear"] and not state["drained"]
                resume = window | {"action": "resume"}
                assert (await client.post("maintenance", json=resume)).status_code == 409
            runtime.submit_batch("prices", make_seed(root))
            assert not runtime.executions[1].worker and not runtime.list_bindings(worker.name)
            assert not runtime.workers[worker.name].online
            assert not host.refresh_status().reason
            with pytest.raises(ProtocolError, match="invalid_session"):
                driver.accept_pulse(store.read_inventory(lease.session)[0], False)
            fresh = driver.accept_pulse(store.read_inventory("")[0], True)
            assert fresh.session != lease.session and not runtime.executions[1].worker
            driver.accept_pulse(store.read_inventory(fresh.session)[0], False)
            if paused:
                assert (await client.get("maintenance")).json()["drained"]
                assert (await client.post("maintenance", json=resume)).status_code == 200
            assert runtime.executions[1].worker == worker.name
            assert runtime.executions[1].dispatch_seq == 1
    with ServiceRuntime(config.database) as recovered:
        assert recovered.executions[1].worker == worker.name
        assert recovered.executions[1].dispatch_seq == 1
        assert not recovered.workers[worker.name].online


@pytest.mark.parametrize("paused", [True, False])
def test_failed_heartbeat(tmp_path: Path, paused: bool) -> None:
    """Require a new lease after a failed heartbeat commit.

    :param tmp_path: Temporary service directories.
    :param paused: Whether dispatch was paused when the Worker reported a fault.
    :returns: None.
    """
    asyncio.run(exercise_failed_heartbeat(tmp_path, paused))


def test_failed_heartbeat_registration(tmp_path: Path) -> None:
    """Withhold a previous lease from timers when a new registration cannot be saved.

    :param tmp_path: Temporary service directories.
    :returns: None after replaying the timer and checking its binding.
    """
    settings, worker, _ = make_configs(tmp_path)
    with (
        LocalWorker(worker.root, worker.name, 1) as host,
        ServiceRuntime(settings.database) as runtime,
    ):
        store = DeliveryStore(host, worker)
        service = SchedulerService(runtime, settings, None)
        driver = service.driver
        lease = driver.accept_pulse(store.read_inventory("")[0], True)
        driver.accept_pulse(store.read_inventory(lease.session)[0], False)
        due = datetime.now(UTC) + timedelta(minutes=5)
        task = replace(make_seed(tmp_path).tasks[0], not_before=due)
        runtime.commit_inputs(datetime.now(UTC), task)
        runtime._db.execute(
            """CREATE TEMP TRIGGER reject_register BEFORE INSERT ON worker_stores
            BEGIN SELECT raise(ABORT,'disk full'); END"""
        )
        with pytest.raises(sqlite3.IntegrityError, match="disk full"):
            driver.accept_pulse(store.read_inventory("")[0], True)
        runtime._db.execute("DROP TRIGGER reject_register")
        with (
            patch("seedrail_scheduler.rpc.dispatch_driver.datetime") as clock,
            patch.object(driver, "synchronize_worker") as deliver,
        ):
            clock.now.return_value = due
            asyncio.run(service.run_cycle())
        assert not runtime.workers[worker.name].online
        assert runtime.executions[1].state == "Ready" and not runtime.executions[1].worker
        deliver.assert_not_awaited()
    with ServiceRuntime(settings.database) as recovered:
        assert not recovered.list_bindings(worker.name)
        assert recovered.executions[1].state == "Ready"


@pytest.mark.parametrize("fault", ["silence", "admission"])
def test_late_offline_timer(tmp_path: Path, fault: str) -> None:
    """Withhold expired or blocked quotes capacity before catching up on timers.

    :param tmp_path: Private journals with one delayed market open.
    :param fault: Either a lost link or an explicit log storage failure.
    :returns: None after verifying that the overdue frame never booked a slot.
    """
    settings, worker, _ = make_configs(tmp_path)
    with (
        LocalWorker(worker.root, worker.name, 1) as host,
        ServiceRuntime(settings.database) as runtime,
    ):
        store = DeliveryStore(host, worker)
        driver = SchedulerService(runtime, settings, None).driver
        lease = driver.accept_pulse(store.read_inventory("")[0], True)
        driver.accept_pulse(store.read_inventory(lease.session)[0], False)
        now = datetime.now(UTC)
        due = now + timedelta(seconds=16)
        runtime.commit_inputs(now, replace(make_seed(tmp_path).tasks[0], not_before=due))
        late = due + timedelta(seconds=1)
        with patch("seedrail_scheduler.rpc.worker_sessions.datetime") as clock:
            clock.now.return_value = late
            if fault == "silence":
                driver.links[worker.name].seen -= 17
                driver.expire_sessions(15)
            else:
                (worker.root / "admission.flag").write_bytes(b"0")
                driver.accept_pulse(store.read_inventory(lease.session)[0], False)
        runtime.advance_before(late)
        assert runtime.executions[1].state == "Ready" and not runtime.list_bindings(worker.name)
    with ServiceRuntime(settings.database) as recovered:
        assert not recovered.executions[1].dispatch_seq


def test_rollback_read_failure(tmp_path: Path) -> None:
    """Lose both a health write and its replay read without reviving a dead lease.

    :param tmp_path: Independent databases for market data and dispatch.
    :returns: None after accepting new work once storage recovers.
    """
    settings, worker, _ = make_configs(tmp_path)
    with (
        LocalWorker(worker.root, worker.name, 1) as host,
        ServiceRuntime(settings.database) as runtime,
    ):
        store = DeliveryStore(host, worker)
        service = SchedulerService(runtime, settings, None)
        driver = service.driver
        lease = driver.accept_pulse(store.read_inventory("")[0], True)
        driver.accept_pulse(store.read_inventory(lease.session)[0], False)
        (worker.root / "admission.flag").write_bytes(b"0")
        runtime._db.execute(
            """CREATE TEMP TRIGGER reject_frame BEFORE INSERT ON runtime_log
            BEGIN SELECT raise(ABORT,'disk full'); END"""
        )
        runtime._db.set_authorizer(
            lambda action, table, column, *_: (
                sqlite3.SQLITE_DENY
                if action == sqlite3.SQLITE_READ and (table, column) == ("runtime_log", "kind")
                else sqlite3.SQLITE_OK
            )
        )
        with pytest.raises(sqlite3.DatabaseError, match="prohibited"):
            driver.accept_pulse(store.read_inventory(lease.session)[0], False)
        runtime._db.set_authorizer(None)
        runtime._db.execute("DROP TRIGGER reject_frame")
        asyncio.run(service.run_cycle())
        runtime.submit_batch("quotes", make_seed(tmp_path))
        assert not driver.links and not runtime.workers[worker.name].online
        assert runtime.executions[1].state == "Ready" and not runtime.list_bindings(worker.name)
    with ServiceRuntime(settings.database) as recovered:
        assert not recovered.executions[1].dispatch_seq


def test_seed_before_service_tick(tmp_path: Path) -> None:
    """Do not reserve a new task between the heartbeat cutoff and the next cycle.

    :param tmp_path: Local journals for the afternoon publication.
    :returns: None when a read leaves the frame alone and a submission waits for capacity.
    """
    settings, worker, _ = make_configs(tmp_path)

    async def send_seed(service: SchedulerService) -> None:
        """Submit a price under the Seeder credential after a read of a missing price.

        :param service: Isolated loopback service.
        :returns: None after checking both HTTP results.
        """
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=service.app),
            base_url="http://127.0.0.1/v1/",
            headers={"Authorization": "Bearer " + settings.token},
        ) as client:
            revision = service.driver.engine.read_revision()
            assert (await client.get("executions/1")).status_code == 404
            assert service.driver.engine.read_revision() == revision
            response = await client.post(
                "seeds?submission_id=prices", content=encode_batch(make_seed(tmp_path))
            )
            assert response.status_code == 200

    with (
        LocalWorker(worker.root, worker.name, 1) as host,
        ServiceRuntime(settings.database) as runtime,
    ):
        store = DeliveryStore(host, worker)
        service = SchedulerService(runtime, settings, None)
        driver = service.driver
        lease = driver.accept_pulse(store.read_inventory("")[0], True)
        driver.accept_pulse(store.read_inventory(lease.session)[0], False)
        driver.links[worker.name].seen -= settings.silence + 1
        asyncio.run(send_seed(service))
        assert not runtime.executions[1].dispatch_seq and not runtime.workers[worker.name].online
        assert driver.accept_pulse(store.read_inventory(lease.session)[0], False) == lease
        assert runtime.executions[1].dispatch_seq == 1
