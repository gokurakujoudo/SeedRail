"""Verify one-shot preview, self-seeding and atomic file delivery."""

import json

import pytest
from scenarios.template_scenario import ROLLOVER, make_request
from seedrail_contracts.seed_batches import read_batch
from seedrail_seeder.seed_command import run_command


def test_export_next_market_day(tmp_path, capsys, monkeypatch):
    """Run the rendered Monday command only after explicitly requesting it.

    :param tmp_path: Temporary group directory.
    :param capsys: Standard output containing preview JSON.
    :param monkeypatch: Restrict relative export paths to the isolated folder.
    :returns: None.
    :raises AssertionError: Preview publishes files or a command loses the requested portfolio.
    """
    monkeypatch.chdir(tmp_path)
    path = make_request(tmp_path, ROLLOVER).template
    args = ["--template", str(path), "--as-of-date", "2026-12-18", "--param", "portfolio=Hong Kong"]
    assert run_command(args) == 0
    preview = json.loads(capsys.readouterr().out)
    assert len(preview["tasks"]) == 2 and not list(tmp_path.glob("*.json"))
    assert preview["tasks"][0]["expected_exit_codes"] is None
    output = tmp_path / "prices.json"
    output.write_text("old data", encoding="utf8")
    assert run_command([*args, "--output", str(output)]) == 0
    assert json.loads(output.read_text(encoding="utf8")) == preview
    command = read_batch(output).tasks[1].argv
    assert command[:7] == (
        "seedrail-seeder",
        "--template",
        str(path),
        "--as-of-date",
        "2026-12-21",
        "--output",
        "prices-2026-12-21.json",
    )
    assert run_command(list(command[1:])) == 0
    monday = read_batch(tmp_path / "prices-2026-12-21.json")
    assert monday.tasks[0].argv == ("import", "exchange", "Hong Kong", "2026-12-21")
    assert not (tmp_path / "prices-2026-12-22.json").exists()


@pytest.mark.parametrize(
    "extra",
    [
        ["--param", "portfolio=A", "--param", "portfolio=B"],
        ["--param", "portfolio=[]"],
        [],
        ["--param", "portfolio=A", "--output", "."],
        ["--param", "portfolio=A", "--output", "fund group.lclcfg"],
    ],
)
def test_preserve_configuration(tmp_path, extra, monkeypatch):
    """Fail malformed exports without damaging an existing group or leaving partial files.

    :param tmp_path: Private group directory.
    :param extra: Parameters or destinations that invalidate publication.
    :param monkeypatch: Resolve destinations within the private group.
    :returns: None.
    :raises AssertionError: An error looks like success or a temporary file survives.
    """
    monkeypatch.chdir(tmp_path)
    path = make_request(tmp_path, ROLLOVER).template
    assert run_command(["--template", str(path), "--as-of-date", "2026-12-18", *extra]) == 1
    assert list(tmp_path.iterdir()) == [path] and path.read_text(encoding="utf8") == ROLLOVER
