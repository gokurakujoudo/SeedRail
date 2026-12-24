"""Verify authenticated submissions and recovery for the Management Seeder."""

import asyncio

from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_contracts.seed_batches import encode_batch


def test_recover_market_receipt(tmp_path):
    """Recover the market handoff by submission ID without a second execution.

    :param tmp_path: Isolated service journals.
    :returns: None.
    :raises AssertionError: A public call mutates the runtime or a replay creates work.
    """

    async def submit_quotes(wire, engine, host):
        """Use the production submission endpoint on the live in-process transport.

        :param wire: Loopback test adapter.
        :param engine: Journal writer.
        :param host: Market Worker.
        :returns: None.
        :raises AssertionError: The scheduler returns an unrelated receipt.
        """
        peer = wire.scheduler.config
        url = f"http://127.0.0.1:{peer.port}/v1/management/seeds/first"
        headers = {"Authorization": "Bearer " + peer.management_token}
        payload = encode_batch(make_seed(wire.root))
        assert (await wire.client.post(url, content=payload)).status_code == 401
        assert (await wire.client.get(url, headers=headers)).status_code == 404
        for _ in range(2):
            receipt = (
                (await wire.client.post(url, content=payload, headers=headers))
                .raise_for_status()
                .json()
            )
            assert receipt["items"][0]["status"] == "added"
            assert receipt["source"] == engine.source
        recorded = (await wire.client.get(url, headers=headers)).raise_for_status().json()
        assert recorded["items"] == receipt["items"] and len(engine.executions) == 1

    asyncio.run(run_scenario(tmp_path, submit_quotes))
