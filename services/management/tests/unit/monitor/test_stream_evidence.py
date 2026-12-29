"""Distinguish a partial journal from a completed healthy stream."""

import asyncio
import base64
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
            reserved = await desk.get(url)
            assert (reserved.status_code, reserved.json()["code"]) == (
                409,
                "awaiting_worker_record",
            )
            assert (await desk.get(url + "&offset=2")).status_code == 404
            path.write_bytes("估值".encode())
            wrong = url + "&source=other&offset=2"
            response = await desk.get(wrong)
            assert response.status_code == 409 and response.json()["code"] == "runtime_changed"
            assert "data" not in response.json() and engine.source not in response.text
            assert (await desk.get(wrong, headers=desk.viewer)).status_code == 403
            pinned = url + "&source=" + engine.source
            original = engine.source

            def switch_journal():
                """Change the source after Management authorizes the original execution.

                :returns: None.
                """
                engine.source = "replacement"

            wire.after = switch_journal
            try:
                changed = await desk.get(pinned)
                assert engine.source != original and wire.after is None
                assert changed.status_code == 409 and changed.json()["code"] == "runtime_changed"
                assert "data" not in changed.json() and "replacement" not in changed.text
            finally:
                engine.source = original
            first = (await desk.get(pinned + "&limit=2")).raise_for_status().json()
            assert first["next_offset"] == 2
            tail = (await desk.get(pinned + "&offset=2")).raise_for_status().json()
            assert tail["source"] == first["source"] == engine.source
            assert tail["execution_id"] == first["execution_id"] == 1
            assert tail["stream"] == first["stream"] == "stdout"
            both = base64.b64decode(first["data"]) + base64.b64decode(tail["data"])
            assert len(both) == tail["next_offset"] == 6 and both.decode() == "估值"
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
        missing = await desk.get("executions/1/logs?stream=stderr")
        assert (missing.status_code, missing.json()["code"]) == (404, "stream_unavailable")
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
