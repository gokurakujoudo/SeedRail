"""Keep diagnostic failures separate from transport and business outcomes."""

import subprocess
from unittest.mock import Mock

import pytest
import seeder_profile


def test_interrupted_sample(tmp_path, monkeypatch):
    """Do not turn a real timeout into a corrupt-file error.

    :param tmp_path: Isolated preview and service sample directory.
    :param monkeypatch: Emulate a child killed during sample collection.
    :returns: None.
    """
    probe = seeder_profile.CaseProfile()
    error = subprocess.TimeoutExpired("seeder", 20)
    monkeypatch.setattr(seeder_profile, "ISOLATED", Mock(side_effect=error))
    output = tmp_path / "stages.json"
    for text in ("", "[1,2", "[]", "[0,0,0,0,{},{}]"):
        output.write_text(text, encoding="utf8")
        with pytest.raises(subprocess.TimeoutExpired) as actual:
            probe.run_preview(b"secret", [], tmp_path, timeout=20)
        assert actual.value is error
    probe.host_files.append((output, 0))
    probe.finish_case()
    assert not probe.seen and not probe.host_files
    assert probe.counts == {
        "process": 4,
        "same_input": 3,
        "missing": 4,
        "hosts": 1,
        "missing_host": 1,
    }
    assert not any("secret" in name for name in probe.counts)


def test_stage_budget():
    """Retain exclusive time and totals without adding duplicate work twice.

    :returns: None.
    """
    probe = seeder_profile.CaseProfile()
    probe.add_sample(10, 60, [12, 20, 23, 56, {"parse": 15, "evaluate": 6}, {"parse": 3}])
    assert probe.times == {
        "launch": 2,
        "imports": 8,
        "probe": 3,
        "exit": 4,
        "other": 12,
        "parse": 15,
        "evaluate": 6,
    }
    assert sum(probe.times.values()) == 50
    assert probe.counts["parse"] == 3
