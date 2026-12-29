"""Check which operators can inspect a quote and what survives a grant change."""

import asyncio
import base64
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import httpx
from management_examples import issue_header, open_monitor
from rpc_examples import make_seed
from rpc_scenarios import WireFaults, run_scenario
from seedrail_management.management_command import parse_grants
from seedrail_scheduler.store.service_runtime import ServiceRuntime
from seedrail_worker.execution_store import finish_report, save_report, write_store
from seedrail_worker.local_worker import LocalWorker
from seedrail_worker.wrapper_pool import reserve_ticket
from session_examples import PASSWORD, open_browser, sign_in

QUOTE = {"task_instance_id": "quotes", "as_of_date": "2026-02-06"}
LOG = "executions/1/logs?stream=stdout"
LINE = b"UK opening price 123.50\n"


@contextmanager
def stage_quote(engine: ServiceRuntime, host: LocalWorker) -> Iterator[None]:
    """Hold a Worker ticket open while the desk reads a real file.

    :param engine: Scheduler with an empty test journal.
    :param host: Worker responsible for the one reserved slot.
    :yields: Control after the quote has been dispatched and its stream created.
    :raises AssertionError: A read or a rejected operation changed the running book.
    """
    batch = replace(make_seed(host.root), scope=("", "funds", "uk"))
    engine.submit_batch("friday", batch)
    task = engine.tasks[batch.tasks[0].key]
    assert task.active_id == 1 and len(engine.list_bindings("market")) == 1
    order = engine.make_order(engine.executions[1])
    revision = engine.read_revision()
    # The test owns the ticket. Keep the health publisher from reaping it.
    with host.lock:
        with write_store(host.root) as db:
            ticket = reserve_ticket(db, order, host.logs)
        try:
            stream = host.logs / ticket.ticket / "stdout"
            stream.parent.mkdir(parents=True)
            stream.write_bytes(LINE)
            yield
            assert stream.read_bytes() == LINE
            assert engine.read_revision() == revision
            assert task.active_id == 1 and engine.executions[1].stop_reason is None
            assert len(engine.list_bindings("market")) == 1
        finally:
            with write_store(host.root) as db:
                save_report(db, finish_report(ticket, "logs"))


def check_denial(
    response: httpx.Response, status: int = 403, code: str = "permission_denied"
) -> None:
    """Check that an error discloses no command, log bytes or execution details.

    :param response: Reply to the user.
    :param status: Expected HTTP status.
    :param code: Expected application error.
    :returns: None.
    :raises AssertionError: The response grants access or exposes the rejected resource.
    """
    assert response.status_code == status
    error = response.json()
    assert error["code"] == code and error["retryable"] is False
    assert not {"data", "definition", "execution_id", "items", "conditions"}.intersection(error)
    assert base64.b64encode(LINE) not in response.content


async def check_role(
    client: httpx.AsyncClient, role: str, source: str, headers: dict[str, str]
) -> None:
    """Read one dispatch as a single-role principal, including negative paths.

    :param client: Isolated Management client with a session or personal token.
    :param role: The sole grant or the reserved administrator name.
    :param source: Expected runtime identity.
    :param headers: Token override, empty for a signed-in administrator.
    :returns: None.
    :raises AssertionError: Authorization deviates from the desk's access matrix.
    """
    accounts = await client.get("accounts", headers=headers)
    config = await client.post("config/status", json={}, headers=headers)
    audit = await client.get("audit", headers=headers)
    assert accounts.status_code == (200 if role in {"audit", "admin"} else 403)
    assert config.status_code == (200 if role in {"audit", "approval"} else 403)
    assert audit.status_code == (200 if role == "audit" else 403)
    detail = await client.get("instances/detail", params=QUOTE, headers=headers)
    attempt = await client.get("executions/1", headers=headers)
    trace = await client.get("executions/1/dispatch", params={"source": source}, headers=headers)
    stream = await client.get(LOG, headers=headers)
    if role != "task_execute":
        cancel = dict(
            action="cancel",
            request_id="cancel-" + role,
            expected_source=source,
            expected_version=0,
            key=QUOTE,
        )
        check_denial(await client.post("operations", headers=headers, json=cancel))
    if role in {"approval", "admin"}:
        for response in (detail, attempt, trace, stream):
            check_denial(response)
        return
    task = detail.raise_for_status().json()
    assert task["key"] == QUOTE and task["source"] == source
    assert task["state"] == "Ready" and task["version"] == 0
    if role == "task_view":
        assert task["limited"] and task["latest_id"] is None and not task["actions"]
        check_denial(attempt, 404, "unknown_execution")
        check_denial(trace, 404, "unknown_execution")
        check_denial(stream)
        return
    assert task["latest_id"] == 1 and task["can_recover"] is (role == "task_execute")
    if role == "audit":
        assert task["actions"] == []
    else:
        assert "cancel" in task["actions"]
    run = attempt.raise_for_status().json()
    assert run["key"] == QUOTE and run["execution_number"] == 1
    assert run["definition"]["scope"] == ["", "funds", "uk"]
    observation = trace.raise_for_status().json()
    assert observation["execution_id"] == 1 and observation["source"] == source
    assert observation["dispatched"] and observation["frame"] and observation["access_stamp"]
    chunk = stream.raise_for_status().json()
    assert chunk["source"] == source and chunk["execution_id"] == 1
    assert base64.b64decode(chunk["data"]) == LINE and chunk["next_offset"] == len(LINE)


async def compare_roles(wire: WireFaults, engine: ServiceRuntime, host: LocalWorker) -> None:
    """Separate task access, template approval, audit and account administration.

    :param wire: In-process service transport.
    :param engine: Private scheduler journal.
    :param host: Worker holding the quote stream.
    :returns: None.
    :raises AssertionError: A role has unexpected rights.
    """
    async with open_monitor(wire) as desk, open_browser(desk) as admin:
        service = desk.service
        reviewer = issue_header(service.store, "reviewer", ["task_group_config_approval"])
        auditor = issue_header(service.store, "auditor", ["audit"])
        service.sessions.set_password("admin", PASSWORD)
        assert (await sign_in(admin, "admin"))["principal"] == "admin"
        with stage_quote(engine, host):
            await check_role(desk, "task_view", engine.source, desk.viewer)
            await check_role(desk, "task_execute", engine.source, desk.other)
            await check_role(desk, "approval", engine.source, reviewer)
            await check_role(desk, "audit", engine.source, auditor)
            await check_role(admin, "admin", engine.source, {})


async def withdraw_grant(wire: WireFaults, engine: ServiceRuntime, host: LocalWorker) -> None:
    """Remove inherited execution access while a Worker reply is in transit.

    :param wire: One-shot callbacks fire after each service has built its response.
    :param engine: Scheduler retaining the registration-time folder path.
    :param host: Worker with the original stdout bytes.
    :returns: None.
    :raises AssertionError: An old response survives revocation or affects a different folder.
    """
    async with open_monitor(wire) as desk:
        sessions = desk.service.sessions
        headers = desk.other
        with stage_quote(engine, host):
            sessions.replace_grants(parse_grants("bob", "task_execute@us"))
            denied = await desk.get("instances/detail", params=QUOTE, headers=headers)
            check_denial(denied, 404, "unknown_instance")
            check_denial(await desk.get(LOG, headers=headers), 404, "unknown_execution")
            sessions.replace_grants(parse_grants("bob", "task_execute@funds,task_view@uk"))
            chunk = (await desk.get(LOG, headers=headers)).raise_for_status().json()
            assert base64.b64decode(chunk["data"]) == LINE
            sessions.replace_grants(parse_grants("bob", "task_execute@funds"))
            inherited = (await desk.get("instances/detail", params=QUOTE, headers=headers)).json()
            assert inherited["latest_id"] == 1 and "cancel" in inherited["actions"]

            def remove_execution() -> None:
                """Keep direct UK status access after the Worker has read the stream.

                :returns: None.
                """
                sessions.replace_grants(parse_grants("bob", "task_view@uk"))

            def after_authorization() -> None:
                """Let the Scheduler authorize the read before arranging revocation.

                :returns: None.
                """
                wire.after = remove_execution

            wire.after = after_authorization
            check_denial(await desk.get(LOG, headers=headers), 403, "grants_changed")
            assert wire.after is None
            check_denial(await desk.get(LOG, headers=headers))
            summary = (await desk.get("instances/detail", params=QUOTE, headers=headers)).json()
            assert summary["limited"] and summary["latest_id"] is None
            assert summary["actions"] == [] and summary["key"] == QUOTE
            sessions.replace_grants(parse_grants("bob", "task_group_config_approval"))
            check_denial(await desk.get("instances/detail", params=QUOTE, headers=headers))
            assert (await desk.post("config/status", headers=headers, json={})).is_success


def test_handoff_roles(tmp_path: Path) -> None:
    """Compare five identities against the same frozen dispatch.

    :param tmp_path: Test-owned runtime, accounts and streams.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, compare_roles))


def test_handoff_revocation(tmp_path: Path) -> None:
    """Deny a delayed log reply and retain the authorized task summary.

    :param tmp_path: Private storage for the revocation scenario.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, withdraw_grant))
