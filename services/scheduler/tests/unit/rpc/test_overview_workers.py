"""Diagnose orders awaiting a Worker without making new reservations."""

import json
from datetime import UTC, date, datetime

from seedrail_contracts.rpc_messages import WorkerPulse
from seedrail_contracts.task_definitions import InstanceKey, TaskSpec
from seedrail_contracts.worker_dispatch import WorkerHealth
from seedrail_scheduler.rpc.overview_queries import OverviewQuery, observe_runtime
from seedrail_scheduler.rpc.runtime_views import RuntimeViews
from seedrail_scheduler.rpc.worker_sessions import WorkerSessions
from seedrail_scheduler.store.service_runtime import ServiceRuntime

DAY = date(2026, 12, 28)
ACCESS = json.dumps(dict(task_view=[""], read_formal=[""], read_temporary=[]))


def make_pulse(name, sequence, lease="", reason=""):
    """Report one slot whose log disk can suspend new admissions.

    :param name: Durable matching Worker name.
    :param sequence: Strictly increasing heartbeat number.
    :param lease: Session echoed after registration.
    :param reason: Storage fault when admission is blocked.
    :returns: A sample for the actual Scheduler session manager.
    """
    now = datetime.now(UTC)
    return WorkerPulse(
        store_id=name,
        boot=1,
        session=lease,
        health=WorkerHealth(
            worker=name,
            generation="first",
            sequence=sequence,
            observed_at=now,
            capacity=1,
            occupied=0,
            available=int(not reason),
            reason=reason,
            blocked_at=now if reason else None,
        ),
        tags=frozenset({"prices"}),
        active=(),
        pending=0,
    )


def test_price_admission(tmp_path):
    """Distinguish a full exchange from reconciliation, a blocked disk and silence.

    :param tmp_path: Isolated market journal.
    :returns: None.
    """
    with ServiceRuntime(tmp_path / "quotes.sqlite") as engine:
        sessions = WorkerSessions(engine)
        view = RuntimeViews(sessions, ["lse", "backup"])
        query = OverviewQuery(ACCESS, DAY, DAY, mode="reason", value="storage_blocked")
        engine.commit_inputs(
            datetime.now(UTC),
            TaskSpec(InstanceKey("bid", DAY), tags={"prices"}),
            TaskSpec(InstanceKey("offer", DAY), tags={"prices"}),
        )
        lease = sessions.accept_pulse(make_pulse("lse", 1), True)
        waiting = observe_runtime(view, query, datetime.now(UTC))
        assert waiting["reasons"] == {"reconciling": 2}
        sessions.accept_pulse(make_pulse("lse", 2, lease.session, "Log disk full"), False)
        blocked = observe_runtime(view, query, datetime.now(UTC))
        assert blocked["reasons"] == {"storage_blocked": 2}
        assert blocked["total"] == 2 and not engine.list_bindings("lse")
        sessions.accept_pulse(make_pulse("backup", 1), True)
        mixed = observe_runtime(view, query, datetime.now(UTC))
        assert mixed["reasons"] == {"mixed": 2} and not mixed["items"]
        sessions.expire_sessions(0)
        assert observe_runtime(view, query, datetime.now(UTC))["reasons"] == {"offline": 2}


def test_slot_reservation(tmp_path):
    """Report capacity only for a truly occupied or reserved matching slot.

    :param tmp_path: Private order book.
    :returns: None.
    """
    with ServiceRuntime(tmp_path / "book.sqlite") as engine:
        sessions = WorkerSessions(engine)
        view = RuntimeViews(sessions, ["lse"])
        lease = sessions.accept_pulse(make_pulse("lse", 1), True)
        sessions.accept_pulse(make_pulse("lse", 2, lease.session), False)
        engine.commit_inputs(
            datetime.now(UTC),
            TaskSpec(InstanceKey("ask", DAY)),
            TaskSpec(InstanceKey("bid", DAY)),
            TaskSpec(InstanceKey("fix", DAY), tags={"cash"}),
        )
        data = observe_runtime(view, OverviewQuery(ACCESS, DAY, DAY), datetime.now(UTC))
        assert data["reasons"] == {"capacity": 1, "dispatch": 1, "tags": 1}
        assert data["workers"][0]["reserved"] == 1
