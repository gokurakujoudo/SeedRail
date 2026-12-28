"""Follow verified market incidents across dependent desks in a reopened journal."""

from datetime import date

from scenarios.incident_series import replay_incidents
from scenarios.incident_story import project_incidents
from seedrail_contracts.task_definitions import InstanceKey
from seedrail_scheduler.store.service_runtime import ServiceRuntime


def test_replay_incidents(tmp_path):
    """Check alarms, blocked settlement, manual reconciliation and historical attribution.

    :param tmp_path: Private workspace for the simulation.
    :returns: None.
    :raises AssertionError: A failed feed releases the wrong report or masks a later outcome.
    """
    path = tmp_path / "incidents.sqlite"
    with ServiceRuntime(path) as engine:
        replay_incidents(engine)
    with ServiceRuntime(path) as engine:
        timeline = project_incidents(engine)
        assert len({day for day, *_ in timeline}) == 15
        assert any(
            day == 12 and "R>E" in links and "A>E" not in links for day, _, _, _, links in timeline
        )
        assert any(
            day == 16 and "A>B" in links and changes.get("A", [""])[0] == "Failure"
            for day, _, _, changes, links in timeline
        )

        def read_day(day):
            """Read the effective state of every task on one date.

            :param day: Calendar day in November.
            :returns: Mapping from desk task to current state.
            """
            return {
                k.task_instance_id.split(".")[-1]: t.state
                for k, t in engine.tasks.items()
                if k.as_of_date == date(2026, 11, day)
            }

        for day, state in (
            (2, "Failure"),
            (3, "Error"),
            (4, "Cancelled"),
            (6, "Overdue"),
            (9, "Interrupted"),
            (12, "Failure"),
            (17, "Paused"),
        ):
            rows = read_day(day)
            assert rows["price"] == state
            assert {rows[k] for k in ("valuation", "publish", "report")} == {"Overdue"}
            assert (rows["incident"] == "Success") == (day in (2, 3, 6, 12))
            assert (rows["exit_alarm"] == "Success") == (day in (2, 12))
        for day in (5, 10, 11, 13, 16, 18):
            assert read_day(day)["report"] == "Success"
        assert read_day(5)["machine_only"] == "Overdue"
        assert (
            read_day(10)["price"] == "ManuallySucceeded"
            and read_day(10)["machine_only"] == "Overdue"
        )
        assert read_day(11)["price"] == "Abolished" and read_day(11)["incident"] == "Success"
        assert read_day(12)["standby_nav"] == "Success"
        assert read_day(13)["incident"] == "WaitDependency"
        assert read_day(16)["price"] == "Failure" and read_day(16)["machine_only"] == "Overdue"
        assert read_day(19)["standby_nav"] == "Success" and read_day(19)["valuation"] == "Overdue"
        assert read_day(20)["price"] == "ManuallySucceeded" and read_day(20)["report"] == "Overdue"
        nav = engine.tasks[InstanceKey("fund.UK.valuation", date(2026, 11, 16))]
        feed = engine.tasks[InstanceKey("market.UK.price", date(2026, 11, 16))]
        assert len(feed.attempts) == 2
        assert engine.executions[nav.attempts[0]].inputs[0].execution_id == feed.attempts[0]


def test_trace_price_error(tmp_path):
    """Compare the impact of one incorrect day and a persistently incorrect vendor.

    :param tmp_path: Temporary journal containing only the fake portfolio.
    :returns: None.
    :raises AssertionError: The trace misses a day or double counts converging paths.
    """
    from scenarios.incident_series import replay_carry
    from seedrail_contracts.cascade_requests import CascadeRequest, RecoveryEnvelope
    from seedrail_scheduler.rpc.recovery_graph import inspect_paths

    with ServiceRuntime(tmp_path / "prices.sqlite") as engine:
        replay_carry(engine, include_market=True)
        assert len(engine.tasks) == 267
        first = InstanceKey("carry.UK.price", date(2026, 10, 23))
        for end, expected in [(first.as_of_date, 46), (date(2026, 12, 23), 132)]:
            envelope = RecoveryEnvelope(
                principal="alice",
                folders=("",),
                confirm=False,
                request=CascadeRequest(key=first, end=end),
            )
            plan = inspect_paths(engine, envelope)
            actionable = [row for row in plan.items.values() if row["action"] == "new"]
            assert len(actionable) == expected
            assert (
                sum(row["key"]["task_instance_id"] == "carry.UK.cumulative" for row in actionable)
                == 44
            )
            assert len(plan.roots) == (1 if expected == 46 else 44)
