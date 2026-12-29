"""Exercise operator-only drain requests and replay of the dispatch boundary."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime

import httpx
import pytest
from rpc_examples import make_configs, make_seed
from seedrail_contracts.rpc_messages import SchedulerSettings
from seedrail_scheduler.domain.execution_records import ControlAction, TaskControl, WorkerSnapshot
from seedrail_scheduler.rpc.scheduler_service import SchedulerService
from seedrail_scheduler.store.service_runtime import ServiceRuntime
from seedrail_worker.execution_store import finish_report, save_report, write_store
from seedrail_worker.local_worker import LocalWorker
from seedrail_worker.rpc.delivery_store import DeliveryStore, inspect_order
from seedrail_worker.wrapper_pool import reserve_ticket

SECRET = "local-maintenance-only"


def test_maintenance_credentials(tmp_path):
    """Keep maintenance separate from all service and Web grants.

    :param tmp_path: Per-test service settings.
    :returns: None.
    """
    config, worker, _ = make_configs(tmp_path)
    for shared in (config.token, worker.token, config.management_token):
        with pytest.raises(ValueError, match="separate token"):
            SchedulerSettings.model_validate(config.model_dump() | {"maintenance_token": shared})
    with ServiceRuntime(config.database) as runtime:
        service = SchedulerService(runtime, config, None)
        assert not any(
            getattr(route, "path", "") == "/v1/maintenance" for route in service.app.routes
        )


async def exercise_maintenance(root):
    """Protect reserved orders and withhold dispatch after a process restart.

    :param root: Private service files.
    :returns: None.
    """
    config, worker, _ = make_configs(root)
    config = SchedulerSettings.model_validate(config.model_dump() | {"maintenance_token": SECRET})
    path = "http://127.0.0.1/v1/maintenance"
    with LocalWorker(worker.root, worker.name, 1) as host:
        store = DeliveryStore(host, worker)
        with ServiceRuntime(config.database) as runtime:
            app = SchedulerService(runtime, config, None)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app)) as client:
                for key in (config.token, config.management_token, worker.token):
                    client.headers["Authorization"] = "Bearer " + key
                    assert (await client.get(path)).status_code == 401
                    assert (
                        await client.post(path, json={"action": "pause", "source": runtime.source})
                    ).status_code == 401
                client.headers["Authorization"] = "Bearer " + SECRET
                before = (await client.get(path)).json()
                assert not before["paused"] and not before["drained"] and before["frame"] == 0
                pause = {"action": "pause", "source": runtime.source}
                for invalid in [
                    pause | {"source": "other"},
                    pause | {"action": "resume", "frame": 2},
                ]:
                    assert (await client.post(path, json=invalid)).status_code == 409
                lease = app.driver.accept_pulse(store.read_inventory("")[0], True)
                app.driver.accept_pulse(store.read_inventory(lease.session)[0], False)
                runtime.submit_batch("prices", make_seed(root))
                runtime.commit_inputs(
                    datetime.now(UTC), TaskControl(runtime.executions[1].key, ControlAction.CANCEL)
                )
                expected = runtime.read_revision() + 2
                paused = (await client.post(path, json=pause)).json()
                assert paused["paused"] and paused["frame"] == expected and not paused["drained"]
                assert (
                    paused["bindings"][0]["execution_id"]
                    == paused["bindings"][0]["dispatch_seq"]
                    == 1
                )
                assert paused["bindings"][0]["stop"] == "cancel"
                assert (await client.post(path, json=pause)).json()["frame"] == expected
                assert runtime.read_revision() == expected
                resume = pause | {"action": "resume", "frame": expected}
                assert (await client.post(path, json=resume)).json()[
                    "code"
                ] == "maintenance_blocked"
                order = runtime.make_order(runtime.executions[1])
                host.request_stop(order)
                app.driver.apply_record(worker.name, inspect_order(host.root, order))
                assert not (await client.get(path)).json()["drained"]
                pulse, records = store.read_inventory(lease.session)
                app.driver.accept_pulse(pulse, False)
                blocked = (await client.post(path, json=resume | {"action": "wait"})).json()
                assert not blocked["drained"]
                assert blocked["workers"]["market"]["unconfirmed"] == [[runtime.source, 1, 1]]
                app.driver.expire_sessions(0)
                offline = (await client.get(path)).json()
                assert not offline["drained"] and not offline["workers"]["market"]["connected"]
                assert offline["workers"]["market"]["unconfirmed"] == [[runtime.source, 1, 1]]
                store.confirm_reports({r.report.ticket: r.report.revision for r in records})
                monday = make_seed(root, 9)
                runtime.submit_batch(
                    "monday", replace(monday, tasks=(replace(monday.tasks[0], depends=None),))
                )
                assert not runtime.executions[2].worker
        with ServiceRuntime(config.database) as runtime:
            app = SchedulerService(runtime, config, None)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app.app),
                headers={"Authorization": "Bearer " + SECRET},
            ) as client:
                assert (await client.get(path)).json()["paused"]
                assert (await client.post(path, json=resume)).status_code == 409
                lease = app.driver.accept_pulse(store.read_inventory("")[0], True)
                app.driver.accept_pulse(store.read_inventory(lease.session)[0], False)
                assert (await client.get(path)).json()["drained"]
                checked = (await client.get(path + "/inspection")).raise_for_status().json()
                assert checked["drained"] and checked["bookings"] == 0
                assert checked["workers"]["market"]["scheduler_port"] == config.port
                assert checked["frame"] == expected
                assert not runtime.executions[2].worker
                for invalid_frame in (str(expected), float(expected), True):
                    invalid = resume | {"frame": invalid_frame}
                    for action in ("wait", "resume"):
                        response = await client.post(path, json=invalid | {"action": action})
                        assert response.status_code == 422
                        assert response.json()["code"] == "invalid_input"
                    assert runtime.maintenance.paused and not runtime.executions[2].worker
                assert (
                    await client.post(path, json=resume | {"frame": expected + 1})
                ).status_code == 409
                assert not runtime.executions[2].worker
                app.driver.links["market"].seen -= config.silence
                assert not (await client.get(path)).json()["drained"]
                stale = (await client.get(path + "/inspection")).raise_for_status().json()
                assert not stale["drained"] and stale["workers"]["market"]["scheduler_port"] is None
                app.driver.accept_pulse(store.read_inventory(lease.session)[0], False)
                runtime._db.execute(
                    "CREATE TEMP TRIGGER reject_control BEFORE INSERT ON runtime_log WHEN new.kind='frame' BEGIN SELECT raise(ABORT,'full'); END"
                )
                assert (await client.post(path, json=resume)).status_code == 503
                assert (await client.get(path)).json()["paused"] and not runtime.executions[
                    2
                ].worker
                runtime._db.execute("DROP TRIGGER reject_control")
                result = (await client.post(path, json=resume)).json()
                assert not result["paused"] and result["frame"] == runtime.read_revision()
                assert runtime.executions[2].worker == "market"
                assert runtime.executions[2].dispatch_seq == 1
                assert (await client.post(path, json=resume)).status_code == 409
        with ServiceRuntime(config.database) as runtime:
            assert not runtime.maintenance.paused and runtime.executions[2].dispatch_seq == 1
            assert runtime.read_receipts("monday")[0]["status"] == "added"


def test_maintenance_replay(tmp_path):
    """Exercise the maintenance protocol with a real Worker journal.

    :param tmp_path: Fresh service data.
    :returns: None.
    """
    asyncio.run(exercise_maintenance(tmp_path))


def test_report_window(tmp_path):
    """Count pending tickets across the 128-record transport limit.

    :param tmp_path: Private journal and test commands.
    :returns: None.
    """
    config, worker, _ = make_configs(tmp_path)
    with (
        LocalWorker(worker.root, worker.name, 1) as host,
        ServiceRuntime(config.database) as runtime,
    ):
        store = DeliveryStore(host, worker)
        runtime.commit_inputs(datetime.now(UTC), WorkerSnapshot("market", 1), make_seed(tmp_path))
        order = runtime.make_order(runtime.executions[1])
        with write_store(host.root) as db:
            for eid in range(1, 130):
                item = order.model_copy(update={"execution_id": eid})
                ticket = reserve_ticket(db, item, host.logs)
                save_report(db, finish_report(ticket, "cancel"))
        pulse, first = store.read_inventory("")
        assert pulse.pending == 129 and len(first) == 128 and not pulse.active
        assert pulse.unconfirmed[-1] == (runtime.source, 129, 1)
        store.confirm_reports({r.report.ticket: r.report.revision for r in first})
        pulse, last = store.read_inventory("")
        assert pulse.pending == len(last) == 1 and last[0].order.execution_id == 129
        store.confirm_reports({last[0].report.ticket: last[0].report.revision})
        assert not store.read_inventory("")[0].pending
