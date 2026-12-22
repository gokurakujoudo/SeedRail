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
    args = [
        "seed",
        "--as-of",
        "20261218",
        "-o",
        "template",
        str(path),
        "-o",
        "parameters.portfolio",
        "Hong Kong",
    ]
    assert run_command(args) == 0
    preview = json.loads(capsys.readouterr().out)
    assert (
        preview["task_group_template_id"] == "pricing"
        and preview["task_group_id"] == "pricing.Hong Kong"
    )
    assert len(preview["tasks"]) == 2 and not list(tmp_path.glob("*.json"))
    policies = {task["task_id"]: task["expected_exit_codes"] for task in preview["tasks"]}
    assert policies == {"prices": None, "next_day_seeder": [0]}
    output = tmp_path / "prices.json"
    output.write_text("old data", encoding="utf8")
    assert run_command([*args, "-o", "output", str(output)]) == 0
    assert json.loads(output.read_text(encoding="utf8")) == preview
    friday = {task.task_id: task for task in read_batch(output).tasks}
    command = friday["next_day_seeder"].argv
    assert command[:10] == (
        "seedrail-seeder",
        "seed",
        "--as-of",
        "20261221",
        "-o",
        "template",
        str(path),
        "-o",
        "output",
        "prices-2026-12-21.json",
    )
    assert run_command(list(command[1:])) == 0
    monday = read_batch(tmp_path / "prices-2026-12-21.json")
    tasks = {task.task_id: task for task in monday.tasks}
    assert tasks["next_day_seeder"].key.task_instance_id == "pricing.Hong Kong.next_day_seeder"
    assert tasks["prices"].argv == ("import", "exchange", "Hong Kong", "2026-12-21")
    assert not (tmp_path / "prices-2026-12-22.json").exists()


@pytest.mark.parametrize(
    "extra",
    [
        ["-o", "parameters.unknown", "A"],
        ["-o", "parameters.portfolio", "[]"],
        [],
        ["-o", "parameters.portfolio", "A", "-o", "output", "."],
        ["-o", "parameters.portfolio", "A", "-o", "output", "fund group.lclcfg"],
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
    assert run_command(["seed", "--as-of", "20261218", "-o", "template", str(path), *extra]) != 0
    assert list(tmp_path.iterdir()) == [path] and path.read_text(encoding="utf8") == ROLLOVER


def test_preview_native_overrides(tmp_path, capsys):
    """Honor native dry runs, short date options and right-biased named overrides.

    :param tmp_path: Private output folder.
    :param capsys: Captured preview text and CLI diagnostics.
    :returns: None.
    :raises AssertionError: A dry run publishes a file or resolves the wrong portfolio.
    """
    path = make_request(tmp_path).template
    target = tmp_path / "feed.json"
    args = [
        "seed",
        "-a",
        "20261218",
        "--dryrun",
        "-o",
        "template",
        str(path),
        "-o",
        "output",
        str(target),
        "-o",
        "parameters.portfolio",
        "A",
        "--override",
        "parameters.portfolio",
        "B",
    ]
    assert run_command(args) == 0
    assert json.loads(capsys.readouterr().out)["task_group_id"] == "pricing.B"
    assert not target.exists()
    assert run_command(["seed", "--help"]) == 0
    assert "parameters.NAME" in capsys.readouterr().out
    assert run_command(["seed", "-o", "template", str(path)]) != 0
    assert "--as-of" in capsys.readouterr().err
