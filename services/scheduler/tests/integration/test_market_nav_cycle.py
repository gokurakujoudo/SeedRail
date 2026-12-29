"""Follow the two market-to-fund templates across a weekend without running processes."""

import asyncio
from datetime import UTC, datetime
from pathlib import Path

from scenarios.pricing_scenario import FRIDAY, LOCAL_WORKER, MONDAY
from seedrail_contracts.task_definitions import InstanceKey
from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted
from seedrail_scheduler.runtime.scheduler_core import StepScheduler
from seedrail_seeder.snapshot_preview import simulate_group
from seedrail_seeder.task_templates import preview_seed
from seedrail_seeder.template_inputs import SeedRequest


def test_complete_market_cycle():
    """Prove both directions, previous-day carry and fallback on a failed primary.

    :returns: None. All 40 executions must dispatch once, including four Seeders.
    :raises AssertionError: The group references, calendar or dispatch evidence differ.
    """
    scheduler = StepScheduler()
    start = datetime(2026, 12, 18, tzinfo=UTC)
    scheduler.post_events(start, LOCAL_WORKER)
    for day in (MONDAY, FRIDAY):
        for name in ("market_close", "fund_nav"):
            path = Path("tests/scenarios") / (name + ".lclcfg")
            batch = asyncio.run(
                preview_seed(SeedRequest(template=path, as_of_date=day, parameters={}))
            )
            assert len(batch.tasks) == 10
            rollover = next(t for t in batch.tasks if t.task_id == "seeder")
            assert rollover.argv[:4] == (
                "seedrail-seeder",
                "advance",
                "--as-of",
                "20261221" if day == FRIDAY else "20261222",
            )
            if day == MONDAY:
                result = asyncio.run(
                    simulate_group(name, path.read_text(encoding="utf8"), day.isoformat())
                )
                assert len(result["preview"]["tasks"]) == 10
                assert any(w["day"] == "2026-12-18" for w in result["warnings"])
            scheduler.post_events(start, batch)
    evidence = {}
    while scheduler.get_next_time() is not None:
        frame = scheduler.step_frame()
        assert not frame.rejected
        for job in frame.dispatches:
            assert job.key not in evidence
            evidence[job.key] = {i.key for i in job.inputs}
            code = 2 if job.key.task_instance_id.endswith(".primary_quotes") else 0
            scheduler.post_events(
                frame.at,
                ExecutionStarted(job.execution_id),
                ExecutionFinished(job.execution_id, code),
            )
    assert len(evidence) == 40
    assert (
        InstanceKey('market_close("UK").publish_prices', FRIDAY)
        in evidence[InstanceKey('market_close("UK").carry_close', MONDAY)]
    )
    assert (
        InstanceKey('fund_nav("UK").publish_nav', FRIDAY)
        in evidence[InstanceKey('fund_nav("UK").carry_nav', MONDAY)]
    )
    for day in (FRIDAY, MONDAY):
        assert (
            InstanceKey('market_close("UK").backup_quotes', day)
            in evidence[InstanceKey('market_close("UK").choose_quotes', day)]
        )
        assert (
            InstanceKey('fund_nav("UK").universe', day)
            in evidence[InstanceKey('market_close("UK").publish_prices', day)]
        )
        assert (
            InstanceKey('market_close("UK").publish_prices', day)
            in evidence[InstanceKey('fund_nav("UK").mark_positions', day)]
        )
        assert (
            InstanceKey('fund_nav("UK").publish_nav', day)
            in evidence[InstanceKey('market_close("UK").archive_prices', day)]
        )
