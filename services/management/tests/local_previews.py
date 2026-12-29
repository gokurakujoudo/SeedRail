"""Run trusted business fixtures with the real JSON evaluator and a fresh event loop.

The production entry point always launches a child. Only routine pytest suites
load this plugin. Deployment tests, interpreter failures and the equivalence
checks retain the real process. No template or evaluation results are cached.
Only use finite, test-owned fixtures here. Threads cannot enforce a hard kill.
"""

import subprocess
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager
from unittest.mock import patch

import pytest
from seedrail_management.config import preview_runner
from seedrail_seeder.snapshot_preview import evaluate_payload

BUSINESS_CASES = {
    "test_configuration_rollout.py",
    "test_grid_creation.py",
    "test_monitor_boundaries.py",
    "test_monthly_backfill.py",
    "test_release_recovery.py",
    "test_review_market.py",
    "test_review_races.py",
}


@contextmanager
def open_evaluator():
    """Give each case its own interpreter substitute and join it on teardown.

    :yields: The transport used for requests from the ASGI loop and worker threads.
    :raises subprocess.CalledProcessError: A request fails inside the evaluator.
    :raises subprocess.TimeoutExpired: A request exceeds the transport deadline.
    """
    with ThreadPoolExecutor(thread_name_prefix="test-preview") as pool:

        def local_transport(body, packages, folder, *, timeout):
            """Keep the byte boundary and run asyncio away from the caller's loop.

            :param body: Original JSON bytes.
            :param packages: Package paths already verified by Management.
            :param folder: Private transport directory, unused outside a real process.
            :param timeout: Diagnostic deadline in seconds.
            :returns: Original UTF-8 result, including classified graph errors.
            :raises subprocess.CalledProcessError: Invalid test data failed evaluation.
            :raises subprocess.TimeoutExpired: The evaluator did not finish in time.
            """
            pending = pool.submit(evaluate_payload, body)
            if not wait([pending], timeout=timeout).done:
                raise subprocess.TimeoutExpired("test-preview", timeout)
            try:
                return pending.result()
            except Exception as exc:
                raise subprocess.CalledProcessError(1, "test-preview") from exc

        yield local_transport


@pytest.fixture(autouse=True)
def use_local_previews(request):
    """Replace just the transport for known test-owned business fixtures.

    :param request: Current pytest item.
    :yields: A business test or a test with the unmodified process boundary.
    """
    path = request.node.path
    business = (
        path.parent.name in {"config", "identity", "monitor", "reviews", "seeding"}
        and path.parent.parent.name == "unit"
        and path.name != "test_preview_runner.py"
    ) or (path.parent.name == "integration" and path.name in BUSINESS_CASES)
    if business:
        with (
            open_evaluator() as transport,
            patch.object(preview_runner, "invoke_interpreter", transport),
        ):
            yield
    else:
        yield
