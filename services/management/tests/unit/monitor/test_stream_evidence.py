"""Distinguish a partial journal from a completed healthy stream."""

import asyncio
from contextlib import contextmanager

from management_examples import open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_worker.execution_store import finish_report, save_report, write_store
from seedrail_worker.wrapper_pool import reserve_ticket


async def exercise_partial(wire, engine, host):
    """Retain the last readable bytes after a pricing log volume fills.

    :param wire: Test services.
    :param engine: Scheduler journal.
    :param host: Worker journal.
    :returns: None.
    """
    engine.submit_batch("quotes", make_seed(wire.root))
    order = engine.make_order(engine.executions[1])
    # Keep the health publisher from reaping the simulated Wrapper.
    with host.lock, open_monitor_context(host, order) as path:
        async with open_monitor(wire) as desk:
            url = "executions/1/logs?stream=stdout"
            assert (await desk.get(url)).json()["code"] == "stream_unavailable"
            path.write_bytes(b"OK")
            item = (await desk.get(url + "&offset=2")).json()
            assert item["source"] == engine.source and item["revision"] == engine.read_revision()
            assert item["observed_at"] and item["execution_id"] == 1
            assert not item["ended"] and not item["complete"]
        path.write_bytes(b"O")
        async with open_monitor(wire) as desk:
            assert (await desk.get(url + "&offset=2")).status_code == 416
    await wire.scheduler.run_cycle()
    async with open_monitor(wire) as desk:
        item = (await desk.get(url)).json()
        assert item["ended"] and not item["complete"]
        assert (await desk.get("executions/1")).json()["state"] == "Error"


@contextmanager
def open_monitor_context(host, order):
    """Model the durable observations made by a Wrapper during storage failure.

    :param host: Journal owner.
    :param order: Frozen pricing command.
    :yields: Stream path inside this test.
    """
    with write_store(host.root) as db:
        fact = reserve_ticket(db, order, host.logs)
    folder = host.logs / fact.ticket
    folder.mkdir(parents=True)
    yield folder / "stdout"
    with write_store(host.root) as db:
        save_report(db, finish_report(fact, "logs"))


def test_incomplete_logs(tmp_path):
    """Avoid marking a short log as successfully completed.

    :param tmp_path: Isolated workspace.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, exercise_partial))
