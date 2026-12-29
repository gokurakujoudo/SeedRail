"""Compare Friday's actual NAV dispatches and journal decisions across two seed policies."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import pytest
from scenarios.pricing_scenario import FRIDAY, LOCAL_WORKER
from seedrail_contracts.seed_batches import SeedBatch
from seedrail_contracts.task_definitions import InstanceKey, TaskState
from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted
from seedrail_scheduler.runtime.scheduler_core import StepScheduler
from seedrail_scheduler.store.journal_codec import encode_frame
from seedrail_seeder.task_templates import preview_seed
from seedrail_seeder.template_inputs import SeedRequest

NAV = 'fund_nav("UK").'
PRICES = 'market_close("UK").'
LIMITS = InstanceKey(NAV + "check_limits", FRIDAY)
PUBLISH = InstanceKey(NAV + "publish_nav", FRIDAY)
PRIMARY = InstanceKey(PRICES + "primary_quotes", FRIDAY)
BACKUP = InstanceKey(PRICES + "backup_quotes", FRIDAY)
CHOOSE = InstanceKey(PRICES + "choose_quotes", FRIDAY)
VALIDATE = InstanceKey(PRICES + "validate_prices", FRIDAY)
OPEN = datetime(2026, 12, 18, tzinfo=UTC)
RELEASE = OPEN + timedelta(hours=17)


async def load_templates(folder: Path, relaxed: bool) -> tuple[SeedBatch, SeedBatch]:
    """Resolve the UK portfolio using only files supplied with this suite.

    :param folder: Private copy of the two candidate definitions.
    :param relaxed: Accept every normal return code and use the default limits requirement.
    :returns: Market close and fund batches for the same Friday.
    """
    market = Path("tests/scenarios/market_close.lclcfg")
    candidate = folder / "fund_nav.lclcfg"
    source = Path("tests/scenarios/fund_nav.lclcfg").read_text(encoding="utf8")
    if relaxed:
        source = source.replace("tasks.check_limits.expected_exit_codes: [0]\n", "")
        source = source.replace("tasks.check_limits(required=status.Success)", "tasks.check_limits")
    candidate.write_text(source, encoding="utf8")
    return (
        await preview_seed(SeedRequest(template=market, as_of_date=FRIDAY, parameters={})),
        await preview_seed(SeedRequest(template=candidate, as_of_date=FRIDAY, parameters={})),
    )


@pytest.mark.parametrize("relaxed", [False, True], ids=["main", "candidate"])
def test_friday_release(tmp_path: Path, capsys: pytest.CaptureFixture[str], relaxed: bool) -> None:
    """Hold publication on main and admit it on the candidate at the same UTC boundary.

    :param tmp_path: Test-owned settings for Friday.
    :param capsys: Export the frame comparison without exposing configuration or command text.
    :param relaxed: Select the candidate change under review.
    :returns: None.
    :raises AssertionError: Timing, acceptance, evidence order or booking changed.
    """
    market, fund = asyncio.run(load_templates(tmp_path, relaxed))
    engine = StepScheduler()
    # Preview identifiers include the private directory. Use stable labels for journal replay.
    engine.post_events(
        OPEN, LOCAL_WORKER, replace(market, seed_id="market"), replace(fund, seed_id="fund")
    )
    trace = sha256()
    frames = 0
    frame = None
    while (at := engine.get_next_time()) is not None and at <= RELEASE:
        frame = engine.step_frame()
        frames += 1
        assert not frame.rejected and frames < 100
        for receipt in frame.receipts:
            assert receipt.task_instance_version == 0
        for job in frame.dispatches:
            code = 2 if job.key in (PRIMARY, LIMITS) else 0
            engine.post_events(
                at + timedelta(seconds=20),
                ExecutionStarted(job.execution_id, at),
                ExecutionFinished(job.execution_id, code),
            )
        trace.update(encode_frame(frame).encode())
        trace.update(b"\n")

    assert frame and frame.at == engine.now == RELEASE
    assert len(engine.tasks) == len(engine.executions) == 20
    choose = engine.executions[engine.tasks[CHOOSE].attempts[0]]
    assert engine.tasks[PRIMARY].state == TaskState.FAILURE
    assert [(item.key, item.state) for item in choose.inputs] == [(BACKUP, TaskState.SUCCESS)]
    assert engine.tasks[VALIDATE].state == TaskState.SUCCESS
    checks = engine.tasks[LIMITS]
    assert checks.spec.expected_exit_codes == (None if relaxed else (0,))
    result = engine.executions[checks.attempts[0]]
    assert result.exit_code == 2 and result.outcome == checks.state
    assert result.outcome == (TaskState.SUCCESS if relaxed else TaskState.FAILURE)
    release = engine.tasks[PUBLISH]
    assert release.state == (TaskState.READY if relaxed else TaskState.WAIT_DEPENDENCY)
    assert release.decision and release.decision.settled
    assert release.decision.verdict == ("SATISFIED" if relaxed else "IMPOSSIBLE")
    assert [item.key for item in release.decision.evidence] == [LIMITS, VALIDATE]
    assert [item.required for item in release.decision.evidence] == [
        None if relaxed else "SuccessGroup",
        "SuccessGroup",
    ]
    assert [item.key for item in frame.dispatches] == ([PUBLISH] if relaxed else [])
    if relaxed:
        assert frame.dispatches[0].inputs == release.decision.evidence
    assert frame.occupied == {"local": int(relaxed)}
    expected = timedelta(seconds=20) if relaxed else timedelta(minutes=30)
    assert engine.get_next_time() == RELEASE + expected
    with capsys.disabled():
        print("Friday release", "candidate" if relaxed else "main", frames, trace.hexdigest())
