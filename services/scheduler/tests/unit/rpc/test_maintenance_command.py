"""Verify guarded local maintenance through the installed command group."""

import json

import httpx
from rpc_examples import make_configs
from seedrail_scheduler.rpc.service_command import run_command


def test_maintenance_command(tmp_path, monkeypatch, capsys):
    """Never infer the runtime, default to a mutation or release a timed-out drain.

    :param tmp_path: Test-owned loopback address.
    :param monkeypatch: Intercept delivery after the command validates local inputs.
    :param capsys: Inspect the operator's diagnostic.
    :returns: None.
    """
    _, _, peer = make_configs(tmp_path)
    config = tmp_path / "maintenance.json"
    config.write_text(peer.model_dump_json())
    calls = []
    responses = []

    async def record_request(self, method, url, **options):
        """Record the exact RPC selected by lclang.

        :param method: GET for status or POST for a guarded operation.
        :param url: Service route.
        :param options: Credential and any serialized intent.
        :returns: Next test-owned observation.
        """
        request = httpx.Request(method, url, **options)
        calls.append(request)
        code, payload = responses.pop(0)
        return httpx.Response(code, json=payload, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "request", record_request)
    args = ["maintenance", "-o", "config", str(config), "-o", "action"]
    identity = ["-o", "source", "prices"]
    guard = [*identity, "-o", "frame", "17"]
    for invalid in (
        ["resume"],
        ["wait", *identity],
        ["status", "-o", "confirm", "yes"],
        ["wait", *guard, "-o", "timeout", "-1"],
    ):
        assert run_command(args + invalid) != 0
    assert run_command([*args, "pause", *identity, "--dryrun"]) == 0
    assert not calls
    responses.extend([(200, {"source": "prices"}), (200, {"paused": True, "frame": 17})])
    assert run_command([*args, "status"]) == 0
    assert run_command([*args, "pause", *identity]) == 0
    assert calls[0].method == "GET" and calls[0].url.path == "/v1/maintenance"
    assert calls[1].method == "POST" and json.loads(calls[1].content)["source"] == "prices"
    assert calls[0].headers["Authorization"] == "Bearer " + peer.token
    capsys.readouterr()
    blocked = (200, {"drained": False, "bindings": [{"execution_id": 314}]})
    responses.extend(
        [blocked, blocked, (200, {"drained": True}), (409, {"code": "maintenance_changed"})]
    )
    assert run_command([*args, "wait", *guard, "-o", "timeout", "0"]) != 0
    captured = capsys.readouterr()
    assert "314" in captured.out + captured.err
    assert run_command([*args, "wait", *guard]) == 0
    assert run_command([*args, "resume", *guard]) != 0
    captured = capsys.readouterr()
    assert "maintenance_changed" in captured.out + captured.err
    assert peer.token not in captured.out + captured.err
    assert json.loads(calls[-1].content)["frame"] == 17
    responses.append((404, {"detail": "Not Found"}))
    assert run_command([*args, "status"]) == 1
    captured = capsys.readouterr()
    assert "404" in captured.out + captured.err
