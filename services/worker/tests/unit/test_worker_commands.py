"""Exercise the real lclang Wrapper command with a market data feed."""

import os
import sys

from seedrail_worker.worker_commands import run_command
from worker_examples import build_request, read_order, save_order


def test_literal_streams(tmp_path, monkeypatch):
    """Preserve Chinese paths, quotes, raw bytes and independent stream order.

    :param tmp_path: Journal with a non-ASCII business directory.
    :param monkeypatch: Scope the Wrapper working directory.
    :returns: None.
    """
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "行情 目录"
    folder.mkdir()
    token = '上海 "A" & 100%'
    code = """import os,sys
assert os.path.basename(os.getcwd())=='行情 目录'
assert sys.argv[1]==os.environ['PORTFOLIO']
for i in range(32):
    os.write(1,b'A'*65536)
    os.write(2,bytes([255])*65536)
sys.exit(2)"""
    request = build_request(
        argv=(sys.executable, "-IB", "-c", code, token),
        cwd=str(folder),
        env=(("portfolio", token),),
    )
    ticket = save_order(tmp_path, request)
    args = ["wrap", "-o", "ticket", ticket]
    assert run_command([*args, "--dryrun"]) == 0
    assert read_order(tmp_path).started_at is None
    assert run_command(args) == 0
    report = read_order(tmp_path)
    assert report.exit_code == 2 and report.reason == "exit"
    assert report.started_at <= report.main_exit_at <= report.finished_at
    logs = tmp_path / "logs" / ticket
    assert (logs / "stdout").read_bytes() == b"A" * (2**21)
    assert (logs / "stderr").read_bytes() == bytes([255]) * (2**21)
    assert os.environ.get("PORTFOLIO") != token
