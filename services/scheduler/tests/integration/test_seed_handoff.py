"""Hand off an exported Friday feed to Monday's delayed portfolio valuation."""

from scenarios.pricing_scenario import OPEN_TIME, send_events
from scenarios.template_scenario import MONDAY, PRICING, VALUATION, make_request
from seedrail_contracts.task_definitions import InstanceKey, TaskSpec, TaskState
from seedrail_scheduler.domain.execution_records import (
    ControlAction,
    ExecutionFinished,
    ExecutionStarted,
    TaskControl,
    WorkerSnapshot,
)
from seedrail_scheduler.runtime.scheduler_core import StepScheduler
from seedrail_seeder.seed_command import run_command


def test_import_friday_after_monday(tmp_path):
    """Bind prior-day holdings after importing an already waiting fund valuation.

    :param tmp_path: Isolated configuration and file exchange directory.
    :returns: None.
    :raises AssertionError: Preview runs a command, import loses a date or delayed binding fails.
    """
    market = StepScheduler()
    for index, (text, day) in enumerate(((VALUATION, "2026-12-21"), (PRICING, "2026-12-18"))):
        request = make_request(tmp_path, text)
        target = tmp_path / f"{day}.json"
        args = [
            "seed",
            "--as-of",
            day.replace("-", ""),
            "-o",
            "template",
            str(request.template),
            "-o",
            "parameters.portfolio",
            "A",
            "-o",
            "output",
            str(target),
        ]
        assert run_command(args) == 0 and len(market.tasks) == index * 3
        assert market.import_seed(target, OPEN_TIME.replace(hour=1)) is None
        frame = market.step_frame()
        assert not frame.rejected and not frame.dispatches
        assert all(item.task_instance_version == 0 for item in frame.receipts)
    stock = market.tasks[InstanceKey('nav("A").stock', MONDAY)]
    bond = market.tasks[InstanceKey('nav("A").bond', MONDAY)]
    assert stock.state == TaskState.WAIT_DEPENDENCY and bond.state == TaskState.PAUSED
    worker = WorkerSnapshot("funds", 1, {"equities", "nav"})
    at = market.now
    price = send_events(market, at, worker).dispatches[0]
    assert price.key.task_instance_id == 'pricing("A").prices'
    fx = InstanceKey("fx().backup", MONDAY)
    final = send_events(
        market,
        at,
        ExecutionStarted(price.execution_id),
        ExecutionFinished(price.execution_id, 2),
        TaskSpec(fx),
        TaskControl(fx, ControlAction.SKIP),
    )
    assert len(final.dispatches) == 1
    valuation = final.dispatches[0]
    assert valuation.key == stock.spec.key and [item.key for item in valuation.inputs] == [
        price.key,
        fx,
    ]
    assert stock.source.task_group_template_id == "nav"
    assert stock.source.task_group_id == 'nav("A")' and stock.spec.expected_exit_codes == (0, 2)
