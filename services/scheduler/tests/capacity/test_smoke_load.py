"""Calibrate native process service time before choosing a rate sweep."""

from pathlib import Path

from capacity.capacity_samples import print_environment
from capacity.native_observations import NativeSamples
from capacity.native_services import CommandLoad, NativeServices


def test_native_calibration(tmp_path: Path) -> None:
    """Observe four fresh commands in a single slot after a two-command warm-up.

    :param tmp_path: Test-owned load folder.
    :returns: None after all acknowledgements.
    """
    print_environment()
    with NativeServices(tmp_path / "probe", CommandLoad()) as services:
        services.warm_up()
        samples = NativeSamples(services)
        services.submit_orders([f"fund{i}" for i in range(4)])
        samples.wait_drain()
        samples.verify_results("calibration")
