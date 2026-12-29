"""Check the Worker journal against real command launches and terminal races."""

import asyncio
import ctypes
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from scenarios.incident_hosts import PRICE_WRITER
from seedrail_scheduler.domain.execution_records import ControlAction, TaskControl
from seedrail_worker.execution_store import write_store
from seedrail_worker.rpc.delivery_store import inspect_order
from seedrail_worker.windows_jobs import check_call, check_empty, kernel
from service_hosts import await_condition


@pytest.mark.parametrize("failure", ["wrapper", "journal", "cancel", "interrupt", "logs"])
def test_interrupt_owner(tmp_path, failure, monkeypatch):
    """Hold an original binding while its result, stop or storage condition changes.

    :param tmp_path: Test-only command and journals.
    :param failure: Controlled boundary between launch and durable confirmation.
    :param monkeypatch: Inject an I/O error inside the test Wrapper only.
    :returns: None.
    """
    if failure == "logs":
        from seedrail_worker import wrapper_pool

        # Real Wrapper pipes deliver bytes only after the command has recorded its launch.
        broken = """
from seedrail_worker.output_streams import OutputStreams
class BrokenVolume:
    def __init__(self,file):
        self.name=file.name
    def __enter__(self):
        return self
    def __exit__(self,*args):
        pass
    def write(self,chunk):
        raise OSError(28,'Test volume full')
copy=OutputStreams.copy_stream
OutputStreams.copy_stream=lambda owner,reader,file:copy(owner,reader,BrokenVolume(file))
"""
        monkeypatch.setattr(
            wrapper_pool,
            "BOOTSTRAP",
            wrapper_pool.BOOTSTRAP.replace("raise SystemExit", broken + "\nraise SystemExit"),
        )

    async def hold_execution(wire, engine, host):
        """Deliver final facts only after the injected fault has taken effect.

        :param wire: Test HTTP endpoints and message pump.
        :param engine: Durable Scheduler writer.
        :param host: Worker owning the Windows Job.
        :returns: None.
        """
        # These barriers deliberately withhold all Worker messages until the selected boundary.
        wire.scheduler.config = wire.scheduler.config.model_copy(update={"silence": 120})
        writer = PRICE_WRITER
        if failure == "logs":
            writer = writer.replace(
                "print('published',flush=True)", "print('published',flush=True); time.sleep(60)"
            )
        batch = make_seed(tmp_path, code=writer)
        if failure == "wrapper":
            batch = replace(batch, tasks=(replace(batch.tasks[0], retries=1),))
        engine.submit_batch("market", batch)
        await wire.scheduler.run_cycle()
        order = engine.make_order(engine.executions[1])
        ticket = engine.executions[1].observation.ticket
        await_condition(
            lambda: (
                (tmp_path / "starts").exists() and host.query_execution(engine.source, 1).started_at
            )
        )
        await wire.scheduler.run_cycle()
        assert engine.executions[1].state == "Running"
        assert len(engine.list_bindings("market")) == 1
        if failure == "wrapper":
            _, process = host.pool.live[ticket]
            check_call(kernel.TerminateProcess(ctypes.c_void_p(process.handle), 1))
            await_condition(lambda: host.query_execution(engine.source, 1).reason == "lost")
            assert check_empty("business-" + ticket) and check_empty("worker-" + ticket)
            assert len(engine.executions) == 1 and engine.list_bindings("market")
            (tmp_path / "publish").touch()
        else:
            if failure == "journal":
                with write_store(host.root) as db:
                    db.execute(
                        "CREATE TRIGGER reject_result BEFORE UPDATE ON executions WHEN new.done=1 BEGIN SELECT raise(ABORT,'storage failure'); END"
                    )
            (tmp_path / "publish").touch()
            if failure == "journal":
                await_condition(lambda: host.read_health().reason)
                assert not inspect_order(host.root, order).report.reason
                wire.worker.due = 0
                await wire.worker.run_cycle()
                assert wire.scheduler.driver.links["market"].pulse.health.reason
                assert not engine.workers["market"].online
                assert engine.executions[1].state == "Running" and engine.list_bindings("market")
                with write_store(host.root) as db:
                    db.execute("DROP TRIGGER reject_result")
            await_condition(lambda: host.query_execution(engine.source, 1).reason)
            if failure in ("cancel", "interrupt"):
                action = ControlAction.CANCEL if failure == "cancel" else ControlAction.INTERRUPT
                engine.commit_inputs(
                    datetime.now(UTC), TaskControl(order.key, action, expected_execution_id=1)
                )
                assert engine.executions[1].stop_reason == failure
        await wire.scheduler.run_cycle()
        result = engine.executions[1]
        expected = {"logs": "logs", "journal": "lost", "wrapper": "lost"}.get(failure, "exit")
        assert result.observation.reason == expected and result.observation.ticket == ticket
        assert result.outcome == ("Success" if expected == "exit" else "Error")
        if failure == "wrapper":
            retry = engine.executions[2]
            assert retry.dispatch_seq == 1 and retry.worker == "market"
            await wire.scheduler.run_cycle()
            await_condition(lambda: host.query_execution(engine.source, 2).reason == "exit")
            await wire.scheduler.run_cycle()
            assert engine.executions[2].outcome == "Success"
            assert engine.executions[2].observation.ticket != ticket
        if failure in ("journal", "logs"):
            wire.worker.due = 0
            await wire.worker.run_cycle()
            assert not engine.workers["market"].online and not host.read_health().available
            assert host.refresh_status().available == 1
            await wire.worker.run_cycle()
            assert engine.workers["market"].online
        assert not engine.list_bindings("market")
        assert (tmp_path / "starts").read_text() == ("QQ" if failure == "wrapper" else "Q")

    asyncio.run(run_scenario(tmp_path, hold_execution))
