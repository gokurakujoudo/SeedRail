"""Drive bounded native Windows bursts and a fixed-rate injection staircase."""

import statistics
from pathlib import Path
from time import perf_counter, sleep

from capacity.capacity_samples import print_environment
from capacity.native_observations import NativeSamples
from capacity.native_services import CommandLoad, NativeServices

WINDOW = 8
SAMPLES_PER_SECOND = 2


def test_native_bursts(tmp_path: Path) -> None:
    """Change one command dimension at a time in a four-command simultaneous burst.

    :param tmp_path: Root containing separate stores and ports for every profile.
    :returns: None after verifying all launches, streams and terminal receipts.
    """
    print_environment()
    cases = {
        "base": CommandLoad(),
        "slots": CommandLoad(slots=2),
        "nodes": CommandLoad(nodes=2),
        "duration": CommandLoad(duration=0.4),
        "children": CommandLoad(children=2),
        "streams": CommandLoad(size=2048),
    }
    for name, profile in cases.items():
        with NativeServices(tmp_path / name, profile) as host:
            host.warm_up()
            samples = NativeSamples(host)
            host.submit_orders([f"fund{i}" for i in range(4)])
            samples.wait_drain()
            samples.verify_results(f"C2 burst {name}")


def measure_rate(host: NativeServices, rate: float, iteration: int, window: int) -> bool:
    """Use wall-clock deadlines independent of completion or report delays.

    :param host: Private Scheduler and single-slot Worker.
    :param rate: Number of arrivals per second.
    :param iteration: One-based trial number.
    :param window: Duration in seconds of each of three averaging periods.
    :returns: Whether the last three sample means show sustained backlog growth.
    """
    host.warm_up()
    samples = NativeSamples(host)
    windows = [[], [], []]
    duration = window * 3
    assert duration * rate == int(duration * rate)
    events = [(index / rate, False, index) for index in range(int(duration * rate))]
    events.extend((i / SAMPLES_PER_SECOND, True, i) for i in range(duration * SAMPLES_PER_SECOND))
    for offset, observe, index in sorted(events):
        target = samples.started + offset
        sleep(max(0.0, target - perf_counter()))
        if observe:
            windows[index // (window * SAMPLES_PER_SECOND)].append(samples.sample_queues())
        else:
            samples.metrics["lag_ms"].append((perf_counter() - target) * 1000)
            host.submit_orders([f"fund{index:03d}"])
    deadline = samples.started + duration
    sleep(max(0.0, deadline - perf_counter()))
    samples.wait_drain()
    first, second, third = map(statistics.mean, windows)
    sustained = first < second < third and third - first > 5 * rate
    samples.verify_results(
        f"C2 {rate}Hz {duration}s trial {iteration}",
        window1=first,
        window2=second,
        window3=third,
        drain=max(0.0, samples.ended - deadline),
        sustained=int(sustained),
    )
    return sustained


def repeat_level(root: Path, rate: float, window: int = WINDOW) -> str:
    """Repeat independent trials without averaging away an inconsistent result.

    :param root: Test-owned parent directory.
    :param rate: Fixed input rate in executions per second.
    :param window: Seconds per averaging period.
    :returns: Classification supported by the three checked trials.
    """
    outcomes = []
    for trial in range(1, 4):
        with NativeServices(root / f"rate-{rate}-{window}-{trial}", CommandLoad()) as host:
            outcomes.append(measure_rate(host, rate, trial, window))
    classification = "growing" if all(outcomes) else "variable" if any(outcomes) else "bounded"
    print(f"C2 {rate}Hz {3 * window}s observed {classification} in 3 runs", flush=True)
    return classification


def test_native_rates(tmp_path: Path) -> None:
    """Repeat each arrival rate with three new service pairs and independent journals.

    :param tmp_path: Private database and business directory parent.
    :returns: None. Mixed outcomes stay inconclusive.
    """
    print_environment()
    for rate in (0.25, 0.5, 1.0, 2.0):
        outcome = repeat_level(tmp_path, rate)
        if outcome == "variable":
            outcome = repeat_level(tmp_path, rate, WINDOW * 2)
        if outcome == "growing":
            midpoint = rate * 0.75
            window = WINDOW * 2 if rate == 0.25 else WINDOW
            if repeat_level(tmp_path, midpoint, window) == "variable":
                repeat_level(tmp_path, midpoint, window * 2)
            break


def test_native_floor(tmp_path: Path) -> None:
    """Check a lower input rate independently of the first uncertain level.

    :param tmp_path: Fresh directories for a three-trial low-rate control.
    :returns: None. The control is inconclusive if its trials disagree.
    """
    print_environment()
    if repeat_level(tmp_path, 0.125) == "variable":
        repeat_level(tmp_path, 0.125, WINDOW * 2)
