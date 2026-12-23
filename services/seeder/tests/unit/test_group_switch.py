"""Protect existing market deliveries when a group is disabled."""

from seedrail_seeder.seed_command import run_command


def test_skip_disabled_market(tmp_path, capsys):
    """Skip before resolving parameters or reading the missing exchange calendar.

    :param tmp_path: A previous delivery beside the Monday template.
    :param capsys: Native CLI feedback.
    :returns: None.
    """
    path = tmp_path / "market.lclcfg"
    path.write_text(
        '__LCL_VERSION__: 1\ntask_group_template_id: "market"\nenabled: False\n'
        'parameters.source.type: "str"\ntasks.load.business_calendar: unknown_calendar\n'
    )
    output = tmp_path / "old.json"
    output.write_bytes(b"Friday")
    args = ["seed", "--as-of", "20260209", "-o", "template", str(path), "-o", "output", str(output)]
    assert run_command(args) == 0
    assert "disabled" in capsys.readouterr().out
    assert output.read_bytes() == b"Friday"
    output.unlink()
    assert run_command(args) == 0
    assert not output.exists()
