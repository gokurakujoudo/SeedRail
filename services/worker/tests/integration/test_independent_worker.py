"""Run an exchange close using only Worker and contracts from this build."""

import shutil
import subprocess
import sys
from pathlib import Path

from worker_examples import build_request


def test_worker_distribution(tmp_path):
    """Deliver a result after the caller has stopped polling.

    :param tmp_path: Disposable installation and Worker directory.
    :returns: None.
    """
    modules = tmp_path / "modules"
    for name in ("seedrail_contracts", "seedrail_worker"):
        shutil.copytree(Path("src") / name, modules / name)
    request = build_request("import sys;print('settled');sys.exit(2)")
    (tmp_path / "request.json").write_text(request.model_dump_json(), encoding="utf8")
    program = """
import sys,time
from pathlib import Path
sys.path.insert(0,str(Path("modules").absolute()))
from seedrail_worker.local_worker import LocalWorker
from seedrail_contracts.worker_dispatch import DispatchRequest
order=DispatchRequest.model_validate_json(Path("request.json").read_bytes())
with LocalWorker(Path("dispatch"),"pricing",1) as host:
    receipt=host.submit_request(order)
    logs=host.logs/receipt.ticket/"stdout"
    deadline=time.monotonic()+12
    while not logs.exists() or not logs.stat().st_size:
        if time.monotonic()>deadline:
            raise RuntimeError(f"Expected output from {receipt.ticket}.")
        time.sleep(.02)
    while not (result:=host.query_execution("daily",1)).reason:
        assert time.monotonic()<deadline
        time.sleep(.02)
    assert result.reason=="exit" and result.exit_code==2
    assert logs.read_bytes().strip()==b"settled"
    assert not any(n.startswith(("seedrail_seeder","seedrail_scheduler")) for n in sys.modules)
    assert result.finished_at >= result.main_exit_at >= result.started_at
    assert host.submit_request(order)==result
"""
    subprocess.run([sys.executable, "-IB", "-c", program], cwd=tmp_path, check=True, timeout=25)
