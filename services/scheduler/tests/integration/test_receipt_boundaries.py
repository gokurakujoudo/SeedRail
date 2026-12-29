"""Hold dispatch replies and recover an independent Worker without guessing acceptance."""

import sqlite3
from contextlib import ExitStack, closing
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from rpc_examples import make_seed
from scenarios.incident_hosts import (
    PRICE_WRITER,
    WORKER,
    prepare_hosts,
    start_scheduler,
    start_worker,
    stop_host,
)
from seedrail_contracts.seed_batches import encode_batch
from seedrail_contracts.task_definitions import InstanceKey
from seedrail_scheduler.domain.execution_records import ControlAction, TaskControl, WorkerSnapshot
from seedrail_scheduler.store.service_runtime import ServiceRuntime
from seedrail_worker.execution_store import finish_report, save_report, write_store
from seedrail_worker.local_worker import LocalWorker
from seedrail_worker.wrapper_pool import reserve_ticket
from service_hosts import await_condition, start_host


@pytest.mark.parametrize("launched", [False, True])
def test_hold_receipt(tmp_path, launched):
    """Lose contact with the original owner before and after Wrapper creation.

    :param tmp_path: Test-owned Scheduler and both Worker journals.
    :param launched: Release the Wrapper before interrupting the Scheduler.
    :returns: None.
    """
    with ExitStack() as stack:
        config, api, control = prepare_hosts(stack, tmp_path, True)
        scheduler, initial = start_scheduler(stack, tmp_path, control)
        if launched:
            (tmp_path / "start-first").touch()
        original = start_worker(stack, tmp_path, True)
        await_condition(lambda: control.get("maintenance").json()["workers"]["market"]["clear"])
        quotes = make_seed(tmp_path, code=PRICE_WRITER)
        api.post("seeds?submission_id=quotes", content=encode_batch(quotes)).raise_for_status()
        await_condition(
            lambda: (tmp_path / "accepted").exists() and (tmp_path / "accepted").read_text()
        )
        if launched:
            await_condition(lambda: (tmp_path / "starts").exists())
        stop_host(scheduler)
        spare = start_worker(stack, tmp_path)
        scheduler, status = start_scheduler(stack, tmp_path, control)
        assert status["source"] == initial["source"]
        assert len(status["bindings"]) == 1 and status["bindings"][0]["worker"] == "market"
        assert not status["bindings"][0]["accepted_at"]
        await_condition(lambda: control.get("maintenance").json()["workers"]["spare"]["clear"])
        other = make_seed(tmp_path, 9, "open('other','a').write('B')")
        independent = replace(other, tasks=(replace(other.tasks[0], depends=None),))
        api.post("seeds?submission_id=other", content=encode_batch(independent)).raise_for_status()
        await_condition(lambda: api.get("executions/2").json()["state"] == "Success")
        assert api.get("executions/2").json()["worker"] == "spare"
        assert (tmp_path / "other").read_text() == "B"
        assert (tmp_path / "starts").exists() == launched
        item = api.get("executions/1").json()
        assert item["state"] == "Ready" and item["worker"] == "market" and item["dispatch_seq"] == 1
        (tmp_path / "deliver").touch()
        await_condition(
            lambda: (
                api.get("executions/1").json()["state"] == "Running"
                and (tmp_path / "starts").exists()
            )
        )
        (tmp_path / "publish").touch()
        await_condition(lambda: api.get("executions/1").json()["state"] == "Success")
        ticket = (tmp_path / "accepted").read_text()
        assert api.get("executions/1").json()["report"]["ticket"] == ticket
        assert (tmp_path / "starts").read_text() == "Q"
        assert (
            api.post("seeds?submission_id=quotes", content=encode_batch(quotes)).json()[0]["status"]
            == "added"
        )
        assert api.get("executions/3").status_code == 404
        await_condition(
            lambda: all(w["clear"] for w in control.get("maintenance").json()["workers"].values())
        )
        for child in (original, spare, scheduler):
            stop_host(child)
    with ServiceRuntime(config.database) as engine:
        assert len(engine.overview.history.dispatches) == 2
        assert not engine.list_bindings("spare") and not engine.list_bindings("market")
        assert [item.worker for item in engine.executions.values()] == ["market", "spare"]
        assert engine.executions[1].observation.ticket == ticket
        assert engine.tasks[quotes.tasks[0].key].retries_used == 0


def test_recover_report_pages(tmp_path):
    """Deliver 129 durable terminal records through a live 128-record report window.

    :param tmp_path: Scheduler, Worker and independent launch trail.
    :returns: None.
    """
    with ExitStack() as stack:
        config, api, control = prepare_hosts(stack, tmp_path)
        spec = make_seed(tmp_path, code="open('unexpected','a').write('x')").tasks[0]
        tasks = [
            replace(spec, key=InstanceKey(f"market_{i:03d}", spec.key.as_of_date))
            for i in range(129)
        ]
        with (
            ServiceRuntime(config.database) as engine,
            LocalWorker(tmp_path / "worker", "market", 129) as host,
        ):
            now = datetime.now(UTC)
            engine.commit_inputs(now, WorkerSnapshot("market", 129, managed=True), *tasks)
            engine.commit_inputs(now, *(TaskControl(t.key, ControlAction.CANCEL) for t in tasks))
            assert len(engine.list_bindings("market")) == 129
            with write_store(host.root) as db:
                for item in engine.list_bindings("market"):
                    ticket = reserve_ticket(db, engine.make_order(item), host.logs)
                    save_report(db, finish_report(ticket, "cancel"))
        scheduler, status = start_scheduler(stack, tmp_path, control)
        assert len(status["bindings"]) == 129
        pause = (
            control.post("maintenance", json={"source": status["source"], "action": "pause"})
            .raise_for_status()
            .json()
        )
        assert not pause["drained"] and len(pause["bindings"]) == 129
        worker = start_host(stack, tmp_path, WORKER)
        await_condition(lambda: control.get("maintenance").json()["drained"])
        assert api.get("executions/129").json()["state"] == "Cancelled"
        stop_host(worker)
        stop_host(scheduler)
    with closing(sqlite3.connect(tmp_path / "worker" / "worker.sqlite")) as db:
        assert db.execute(
            "SELECT count(*) FROM executions WHERE done=1 AND confirmed=revision"
        ).fetchone() == (129,)
    with ServiceRuntime(config.database) as engine:
        assert not engine.list_bindings("market") and not (tmp_path / "unexpected").exists()
        assert len(engine.overview.history.dispatches) == len(engine.executions) == 129
        assert all(
            item.state == "Cancelled" and item.dispatch_seq == 1
            for item in engine.executions.values()
        )
        assert engine._db.execute(
            "SELECT count(*) FROM hook_events WHERE topic='execution.status_changed' AND json_extract(payload,'$.after')='Cancelled'"
        ).fetchone() == (129,)
