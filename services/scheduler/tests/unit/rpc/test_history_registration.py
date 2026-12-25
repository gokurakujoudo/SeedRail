"""Keep regional scopes and selected rows bound to the same valuation plan."""

import asyncio
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

import pytest
from rpc_scenarios import run_scenario
from seedrail_contracts.historical_seeds import HistoricalRequest
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.seed_batches import SeedBatch
from seedrail_contracts.task_definitions import InstanceKey, TaskSpec
from seedrail_scheduler.rpc.history_registration import register_window


def test_bind_portfolio_window(tmp_path):
    """Reject a changed portfolio, private input or stale version before dispatch.

    :param tmp_path: One independent scheduler and Worker.
    :returns: None.
    :raises AssertionError: An unconfirmed effect reaches dispatch.
    """

    async def replace_quote(wire, engine, host):
        """Exercise trusted transport invariants independently of the Web form.

        :param wire: Private transport.
        :param engine: In-memory graph backed by the test journal.
        :param host: Pricing Worker.
        :returns: None.
        :raises AssertionError: An invalid preview is accepted.
        """
        view = wire.scheduler.management
        now = datetime.now(UTC)
        key = InstanceKey("fx", date(2026, 11, 5))
        original = TaskSpec(
            key, argv=("spot", "uk"), task_id="spot", not_before=now + timedelta(minutes=1)
        )
        day = SeedBatch(
            1, "desk1", key.as_of_date, "fx", "fx", "v1", (), (original,), scope=("", "uk")
        )
        engine.commit_inputs(now, day)
        proposed = replace(day, scope=("", "us"))
        window = HistoricalRequest(days=(proposed,), grants=("us",))
        for invalid in (
            window,
            window.model_copy(update=dict(days=(day, day))),
            window.model_copy(update=dict(days=(day,))),
        ):
            with pytest.raises(ProtocolError):
                register_window(view, invalid)
        window = window.model_copy(update=dict(grants=("",)))
        plan = register_window(view, window)
        assert plan["items"][0]["version"] == 0
        confirmed = window.model_copy(update=dict(confirmation=plan["confirmation"]))
        changed = replace(original, env=(("REGION", "US"),))
        for invalid in (
            confirmed,
            confirmed.model_copy(update=dict(selected=("unseen",))),
            confirmed.model_copy(update=dict(days=(replace(proposed, tasks=(changed,)),))),
        ):
            with pytest.raises(ProtocolError):
                register_window(view, invalid)
        override = window.model_copy(update=dict(deadline=now - timedelta(minutes=1)))
        comparison = register_window(view, override)
        assert comparison["items"][0]["invalid_window"]
        with pytest.raises(ProtocolError):
            register_window(
                view,
                override.model_copy(
                    update=dict(
                        confirmation=comparison["confirmation"],
                        selected=(comparison["items"][0]["key"],),
                    )
                ),
            )
        # The waiting quote becomes eligible between the final read and admission.
        with patch("seedrail_scheduler.rpc.history_registration.datetime") as clock:
            clock.now.return_value = now + timedelta(minutes=2)
            with pytest.raises(ProtocolError) as failure:
                register_window(view, confirmed)
            assert failure.value.code == "history_changed"
        assert len(engine.versions[key]) == 1
        assert not engine.switching

    asyncio.run(run_scenario(tmp_path, replace_quote))
