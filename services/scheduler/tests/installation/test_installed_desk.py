"""Run installed Windows launchers against disposable databases and real market commands."""

import json
import os
import re
import shutil
import socket
import subprocess
from contextlib import contextmanager
from uuid import uuid4

import httpx
from installation.clean_environments import COMMANDS, install_services
from installation.market_rehearsal import exercise_market, verify_report
from rpc_examples import make_configs
from seedrail_worker.windows_jobs import ProcessJob
from service_hosts import await_condition


def write_settings(folder):
    """Reserve a private desk and write test-only credentials.

    :param folder: Runtime path retained across a same-version restart.
    :returns: Management URL and maintenance address.
    :raises OSError: A port or a file is unavailable.
    """
    scheduler, worker, _ = make_configs(folder)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        while port in (worker.port, scheduler.port):
            scheduler, worker, _ = make_configs(folder)
    maintenance = dict(port=scheduler.port, token=uuid4().hex)
    files = dict(
        scheduler=dict(scheduler.model_dump(mode="json"), maintenance_token=maintenance["token"]),
        worker=worker.model_dump(mode="json"),
        maintenance=maintenance,
        management=dict(
            port=port,
            database=str(folder / "desk.sqlite"),
            scheduler=dict(port=scheduler.port, token=scheduler.management_token),
        ),
    )
    for name, values in files.items():
        (folder / f"{name}.json").write_text(json.dumps(values), encoding="utf8")
    return f"http://127.0.0.1:{port}/", maintenance


def issue_access(folder, tools, principal, rights):
    """Issue distinct local grants through the installed Management command.

    :param folder: Private configuration directory.
    :param tools: Clean environment script directory.
    :param principal: Local test identity.
    :param rights: Comma-separated root grants.
    :returns: HTTP authorization header.
    :raises subprocess.CalledProcessError: Account provisioning failed.
    :raises AssertionError: No personal token was emitted.
    """
    body = subprocess.check_output(
        [
            tools / "seedrail-management.exe",
            "access",
            "-o",
            "config",
            "management.json",
            "-o",
            "principal",
            principal,
            "-o",
            "rights",
            rights,
        ],
        cwd=folder,
        timeout=60,
    )
    tokens = re.findall(rb"(?<![\w-])[A-Za-z0-9_-]{43}(?![\w-])", body)
    assert len(tokens) == 1
    return {"Authorization": "Bearer " + tokens[0].decode()}


@contextmanager
def serve_installation(folder, tools, url, actor):
    """Own all three launchers and their descendants before the first instruction.

    :param folder: Test-only service data and settings.
    :param tools: Clean environment scripts.
    :param url: Web address.
    :param actor: Operator token header.
    :yields: Authenticated Management client.
    :raises OSError: A process or its Windows job could not start.
    :raises AssertionError: Services did not become ready or finish.
    """
    job = ProcessJob("seedrail-rehearsal-" + uuid4().hex)
    try:
        for name in ("scheduler", "worker", "management"):
            child = job.start_process(
                (str(tools / f"seedrail-{name}.exe"), "serve", "-o", "config", f"{name}.json"),
                folder,
                dict(os.environ, PYTHONNOUSERSITE="1"),
            )
            child.close_handle()
        with httpx.Client(base_url=url + "v1/", headers=actor, trust_env=False, timeout=45) as desk:
            page = await_condition(lambda: desk.get(url))
            assert page.is_success and "<script" in page.text
            await_condition(lambda: desk.get("workers").is_success)
            yield desk
    finally:
        try:
            job.stop_processes()
            await_condition(lambda: not job.count_processes())
        finally:
            job.close_handle()


def control_dispatch(folder, tools, action, observed=None):
    """Bind maintenance requests to the observed source and pause frame.

    :param folder: Disposable service directory.
    :param tools: Installed command folder.
    :param action: Status, pause, wait or resume.
    :param observed: Prior response, if required by this action.
    :returns: Scheduler maintenance state.
    :raises subprocess.CalledProcessError: The maintenance command failed.
    :raises ValueError: Response was not JSON.
    """
    args = [
        tools / "seedrail-scheduler.exe",
        "maintenance",
        "-o",
        "config",
        "maintenance.json",
        "-o",
        "action",
        action,
    ]
    if observed:
        args.extend(["-o", "source", observed["source"]])
        if action != "pause":
            args.extend(["-o", "frame", str(observed["frame"])])
    payload = subprocess.check_output(args, cwd=folder, timeout=90)
    return json.loads(next(line for line in payload.splitlines() if line.startswith(b"{")))


def test_installed_services(tmp_path, monkeypatch):
    """Prove that launchers, Web assets, logs, permissions and snapshots survive restart.

    :param tmp_path: Empty per-test workstation.
    :param monkeypatch: Clear inherited development import paths for all launchers.
    :returns: None.
    :raises AssertionError: Installation, maintenance or a real dispatch lost evidence.
    """
    for name in ("PYTHONHOME", "PYTHONPATH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PYTHONNOUSERSITE", "1")
    for name in COMMANDS:
        install_services(tmp_path / name, (name,))
    tools = install_services(tmp_path / "workstation", COMMANDS)
    folder = tmp_path / "market"
    folder.mkdir()
    url, _ = write_settings(folder)
    actor = issue_access(folder, tools, "alice", "task_execute,task_group_config_edit")
    approver = issue_access(folder, tools, "bob", "task_group_config_approval")
    with serve_installation(folder, tools, url, actor) as desk:
        report, scope = exercise_market(desk, tools, approver)
        limited = issue_access(folder, tools, "reporting", f"task_view@{scope}")
        state = control_dispatch(folder, tools, "status")
        paused = control_dispatch(folder, tools, "pause", state)
        assert control_dispatch(folder, tools, "wait", paused)["drained"]
        verify_report(desk, report, paused["source"])
    # Keep the offline original and restart only the restored full deployment at its old path.
    snapshot = tmp_path / "offline"
    shutil.copytree(folder, snapshot)
    folder.rename(tmp_path / "original")
    shutil.copytree(snapshot, folder)
    with serve_installation(folder, tools, url, actor) as desk:
        assert control_dispatch(folder, tools, "wait", paused)["drained"]
        verify_report(desk, report, paused["source"])
        visible = desk.get("instances", headers=limited).raise_for_status().json()["items"]
        assert visible and all(row["group"] == 'reports("UK")' for row in visible)
        assert not control_dispatch(folder, tools, "resume", paused)["paused"]
        print("Restored all three services, original dispatch inputs and both log streams.")
