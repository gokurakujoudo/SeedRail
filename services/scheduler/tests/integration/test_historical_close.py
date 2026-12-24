"""Run both example groups across ten consecutive historical dates."""

from scenarios.historical_close import replay_close


def test_replay_ten_days(tmp_path, capsys):
    """Verify two automatic chains and recover the frozen journal for the Grid.

    :param tmp_path: Empty private workspace.
    :param capsys: Expose the measured dispatch counts after replay.
    :returns: None.
    :raises AssertionError: Cross-weekend or fallback evidence is wrong.
    """
    counts, frames = replay_close(tmp_path / "history.sqlite")
    assert sum(counts.values()) == 161
    with capsys.disabled():
        print(f"Ten-day replay, {frames} frames, dispatches {counts}", flush=True)
