"""Exercise the actual command used by a scheduled rollover."""

import httpx
from seedrail_seeder.seed_command import run_command


def test_advance_prices(monkeypatch, capsys):
    """Submit a fixed Monday date without exporting a file or exposing authorization.

    :param monkeypatch: Isolated service endpoint and Worker environment.
    :param capsys: CLI output streams.
    :returns: None.
    :raises AssertionError: The date, destination, or exit status is incorrect.
    """
    args = ["advance", "--as-of", "20261221"]
    assert run_command([*args, "--dryrun"]) == 0
    monkeypatch.setenv("SEEDRAIL_MANAGEMENT_PORT", "8719")
    monkeypatch.setenv("SEEDRAIL_CONTINUATION", "grant-for-the-monday-portfolio")
    monkeypatch.setenv("SEEDRAIL_PARENT_EXECUTION", "701")
    replies = iter(["registered", "disabled", "rejected"])

    async def post_day(self, url, *, headers, json):
        """Return Management's decision after checking the fixed target.

        :param url: Destination.
        :param headers: Private authorization.
        :param json: Business date.
        :returns: Registration receipt.
        :raises AssertionError: The Worker can submit arbitrary parameters.
        """
        assert url == "http://127.0.0.1:8719/v1/seeders/advance"
        assert headers["Authorization"] == "Bearer grant-for-the-monday-portfolio"
        assert json == {"day": "2026-12-21", "execution": 701}
        return httpx.Response(
            200, request=httpx.Request("POST", url), json={"status": next(replies)}
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post_day)
    assert run_command(args) == 0
    assert run_command(args) == 3
    assert run_command(args) != 0
    captured = capsys.readouterr()
    assert "grant-for-the-monday" not in captured.out + captured.err
