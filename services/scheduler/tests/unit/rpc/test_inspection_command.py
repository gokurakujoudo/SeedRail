"""Check the limits of local inspections before trusting a maintenance result."""

import asyncio
import json
from datetime import UTC, datetime

import httpx
from rpc_examples import make_configs, make_seed
from seedrail_scheduler.domain.execution_records import WorkerSnapshot
from seedrail_scheduler.rpc.scheduler_service import SchedulerService
from seedrail_scheduler.rpc.service_command import run_command
from seedrail_scheduler.store.service_runtime import ServiceRuntime


def test_inspect_status(tmp_path):
    """Inspect the same journal before and after a booking, without a service tick.

    :param tmp_path: Only test-owned configuration, service files and credentials.
    :returns: None.
    """

    async def query_runtime():
        """Verify policy, binding, service identity and immutable read behaviour.

        :returns: None.
        """
        settings, _, _ = make_configs(tmp_path)
        secret = "maintenance-token-opaque"
        config = settings.model_copy(update={"maintenance_token": secret})
        with ServiceRuntime(settings.database) as engine:
            service = SchedulerService(engine, config, None)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=service.app), base_url="http://127.0.0.1"
            ) as client:
                url = "/v1/maintenance/inspection"
                client.headers["Authorization"] = "Bearer " + settings.token
                assert (await client.get(url)).status_code == 401
                client.headers["Authorization"] = "Bearer " + secret
                empty = (await client.get(url)).raise_for_status().json()
                assert empty["history"]["revision"] == empty["history"]["frames"] == 0
                assert empty["history"]["schema"] == 6 and not empty["drained"]
                assert empty["workers"]["market"]["fresh"] is False
                assert empty["workers"]["market"]["scheduler_port"] is None
                assert empty["loaded_port"] == settings.port and empty["release"] == "0.0.15"
                engine.commit_inputs(datetime.now(UTC), WorkerSnapshot("market", 1))
                engine.submit_batch("prices", make_seed(tmp_path))
                original = engine.read_revision(), engine.now, engine.maintenance
                for _ in range(2):
                    reply = await client.get(url)
                    assert secret not in reply.text and settings.token not in reply.text
                    assert "argv" not in reply.text and "quotes" not in reply.text
                    data = reply.raise_for_status().json()
                    assert data["bookings"] == 1 and not data["drained"]
                    assert data["history"]["revision"] == original[0]
                    assert data["history"]["executions"] == data["history"]["tasks"] == 1
                    assert data["history"]["frames"] > 0
                    assert data["history"]["pending_events"] == 0
                    assert data["source"] == engine.source
                    assert [job.execution_id for job in engine.list_bindings("market")] == [1]
                    assert (engine.read_revision(), engine.now, engine.maintenance) == original

    asyncio.run(query_runtime())


def test_compare_files(tmp_path, monkeypatch, capsys):
    """Distinguish a saved edit from the port the running Scheduler reports.

    :param tmp_path: Local settings with opaque test secrets.
    :param monkeypatch: Provide one independent service observation.
    :param capsys: Separate public diagnostics from the CLI exit code.
    :returns: None.
    """
    monkeypatch.chdir(tmp_path)
    settings, node, peer = make_configs(tmp_path)
    files = {
        "scheduler": dict(port=8400, token=settings.token, workers={node.name: dict(port=8401)}),
        "worker": dict(name=node.name, port=8401, scheduler_port=8409, token=node.token),
        "management": dict(scheduler=dict(port=8400, token=peer.token)),
    }
    args = ["inspect", "-o", "mode", "settings"]
    for name, fields in files.items():
        (tmp_path / name).write_text(json.dumps(fields))
        args.extend(["-o", name, name])
    assert run_command(args) != 0
    captured = capsys.readouterr()
    assert "scheduler_port" in captured.out and "8409" in captured.out
    assert "8400" in captured.out and "conflict" in captured.out
    assert settings.token not in str(captured) and node.token not in str(captured)
    (tmp_path / "worker").write_text('{"name":"market","port":8401,"scheduler_port":8400}')
    assert run_command(args) == 0
    match = json.loads(capsys.readouterr().out)
    assert match["loaded"] is None and match["finding"] == "consistent_files"
    assert all(row["path"].startswith(str(tmp_path)) for row in match["files"])
    (tmp_path / "worker").write_text('{"scheduler_port":false}')
    assert run_command(args) != 0
    assert "unknown" in capsys.readouterr().out
    assert run_command(["inspect", "-o", "mode", "settings"]) != 0
    assert "unknown" in capsys.readouterr().out
    assert run_command(args + ["-o", "peer", "missing"]) != 0
    lost = json.loads(capsys.readouterr().out)
    assert lost["observation"] == "unavailable" and lost["files"][0]["saved"] == 8400
    assert run_command(args + ["-o", "bad", "no"]) != 0
    assert run_command(["inspect", "-o", "mode", "resume"]) != 0
    assert run_command(["inspect", "-o", "mode", "status"]) != 0
    assert run_command(args + ["--dryrun"]) == 0


def test_check_loaded(tmp_path, monkeypatch, capsys):
    """Refuse to attribute configuration to an unreachable or different service.

    :param tmp_path: Private role files.
    :param monkeypatch: Observe every request without starting a socket.
    :param capsys: Capture status, errors and read-only settings comparisons.
    :returns: None.
    :raises httpx.ConnectError: The simulated maintenance peer is unavailable.
    """

    async def observe_status(self, method, url, **options):
        """Accept just the documented read-only request.

        :param self: Local transport.
        :param method: HTTP verb.
        :param url: Local Scheduler URL.
        :param options: Credential and request correlation.
        :returns: One observed service report.
        :raises httpx.ConnectError: A connection fails.
        """
        assert method == "GET" and url.endswith("/v1/maintenance/inspection")
        assert options["headers"]["Authorization"] == "Bearer " + peer.token
        if not answers:
            raise httpx.ConnectError("not reachable")
        code, payload = answers.pop(0)
        return httpx.Response(code, json=payload, request=httpx.Request(method, url))

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(httpx.AsyncClient, "request", observe_status)
    _, _, peer = make_configs(tmp_path)
    (tmp_path / "peer").write_text(peer.model_dump_json())
    base = ["inspect", "-o", "peer", "peer", "-o", "mode"]
    status = dict(
        release="0.0.15",
        loaded_port=peer.port,
        source="a" * 32,
        frame=38,
        paused=True,
        bookings=0,
        drained=False,
        history=dict(schema=6, revision=50, tasks=3, executions=4, frames=10, pending_events=1),
        workers={
            "market": dict(
                fresh=True, connected=True, clear=False, pending=1, scheduler_port=peer.port
            )
        },
        token=peer.token,
    )
    answers = [
        (200, status),
        (200, status),
        (200, status),
        (200, {**status, "workers": {}}),
        (200, {**status, "workers": {"market": {**status["workers"]["market"], "fresh": False}}}),
        (403, status),
        (200, {"token": peer.token}),
    ]
    assert run_command(base + ["status"]) == 0
    captured = capsys.readouterr()
    assert peer.token not in str(captured)
    assert not json.loads(captured.out)["drained"]
    (tmp_path / "changed").write_text('{"port":8401}')
    assert run_command(base + ["settings", "-o", "scheduler", "changed"]) != 0
    assert "conflict" in capsys.readouterr().out
    (tmp_path / "worker").write_text('{"name":"market","scheduler_port":8400}')
    assert run_command(base + ["settings", "-o", "worker", "worker"]) != 0
    observed = json.loads(capsys.readouterr().out)
    assert observed["files"][1]["observed"] == peer.port
    assert observed["files"][4]["observed"] == "market"
    (tmp_path / "worker").write_text(json.dumps(dict(name="market", scheduler_port=peer.port)))
    assert run_command(base + ["settings", "-o", "worker", "worker"]) != 0
    assert json.loads(capsys.readouterr().out)["finding"] == "conflict"
    assert run_command(base + ["settings", "-o", "worker", "worker"]) != 0
    stale = json.loads(capsys.readouterr().out)
    assert stale["finding"] == "unknown"
    assert stale["files"][1]["observed"] is None and stale["files"][4]["observed"] is None
    for _ in range(3):
        assert run_command(base + ["status"]) != 0
        captured = capsys.readouterr()
        assert peer.token not in str(captured) and "unknown" in str(captured).lower()
    assert not answers


def test_check_copy(tmp_path, capsys, monkeypatch):
    """Seal and verify an empty closed journal without issuing a network operation.

    :param tmp_path: Private original, copy and external manifest.
    :param capsys: Inspect JSON separately from the native command status.
    :param monkeypatch: Confine all file paths to this test.
    :returns: None.
    """
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "original.sqlite"
    with ServiceRuntime(source) as runtime:
        identity = runtime.source
        revision = runtime.read_revision()
    base = ["inspect", "-o", "mode"]
    seal = [
        "reference",
        "-o",
        "source",
        identity,
        "-o",
        "revision",
        str(revision),
        "-o",
        "database",
        source.name,
    ]
    assert run_command(base + seal) == 0
    record = json.loads(capsys.readouterr().out)
    assert record["source"] == identity and record["revision"] == revision
    (tmp_path / "copy.sqlite").write_bytes(source.read_bytes())
    manifest = tmp_path / "reference.json"
    manifest.write_text(json.dumps(record))
    verify = [*base, "snapshot", "-o", "database", "copy.sqlite", "-o", "reference", manifest.name]
    assert run_command(verify) == 0
    assert json.loads(capsys.readouterr().out)["verified"]
    for invalid in ({}, []):
        manifest.write_text(json.dumps(invalid))
        assert run_command(verify) != 0
