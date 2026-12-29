"""Evaluate identity changes against actual future dates without mutating any registered task."""

import asyncio
import json
from dataclasses import replace

import pytest
from management_examples import issue_header, open_monitor
from rpc_examples import make_seed
from rpc_scenarios import run_scenario
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.task_definitions import InstanceKey, TaskState
from seedrail_management.config.config_models import ConfigRequest
from seedrail_management.config.continuation_impact import map_identity
from seedrail_management.config.reference_scan import find_references
from seedrail_management.config.template_impact import inspect_impact
from seedrail_management.identity.folder_access import DeskIdentity

PRICES = """__LCL_VERSION__: 1
task_group_template_id: "prices"
parameters.book.type: "str"
parameters.source.type: "str"
identity_parameters: ["book", "source"]
seeder.business_calendar: calendars.ALL_WEEKDAYS
seeder.argv: seed_next(next_seeder_date)
seeder.not_before: at_time(as_of_date, "16:00+00:00")
tasks.publish.argv: ["publish", book, source]
"""
NEW = PRICES.replace('["book", "source"]', '["book"]').replace("tasks.publish", "tasks.close")
NAV = PRICES.replace('"prices"', '"nav"') + "tasks.publish.depends: groups.prices(book).publish\n"


def test_trace_references():
    """Distinguish lexical references from comments and unrelated group names.

    :returns: None.
    """
    assert find_references("# groups.fx()\nlabel: 'groups.fx()'", "fx") == []
    assert find_references('up: groups["fx-prices"](curr(book)).fix', "fx-prices") == [(1, "fix")]
    assert find_references("up: groups.fx(book).fix | groups.fx2().close", "fx") == [(1, "fix")]
    assert find_references("q: groups[key](book)", "fx") == [(1, "")]
    assert find_references("q: groups.fx(book)", "fx") == [(1, "")]
    assert find_references("q: groups.fx(", "fx") == [(0, "")]
    assert find_references("q: groups.fx", "fx") == [(1, "")]
    assert find_references("q: groups.fx(book)?.fix", "fx") == [(1, "fix")]
    assert find_references("q: groups.fx(book).", "fx") == [(1, "")]
    assert find_references("q: groups.fx(book]", "fx") == [(1, "")]
    assert find_references("q: tasks. | tasks | tasks[key]", "fx", local=True) == []
    assert find_references("q: tasks?.fix | other.tasks?.ignored", "fx", local=True) == [(1, "fix")]


def test_validate_keys():
    """Check defaults, lost inputs and same-spelling values of different types.

    :returns: None.
    """
    template = dict(
        enabled=True,
        identity_parameters=["region"],
        parameters={"region": dict(type="int", default=None)},
    )
    assert map_identity("fx", template, {})["problem"] == "region · missing"
    assert map_identity("fx", template, {"region": True})["problem"] == "region · expected int"
    assert map_identity("fx", template, {"region": 1, "other": 1})["problem"] == "other · removed"
    assert map_identity("fx", template, {"region": 1}) == dict(after="fx(1)")
    factors = dict(
        enabled=True,
        identity_parameters=["lot"],
        parameters={"lot": dict(type="float", default=None)},
    )
    # A new main permits fractional lots. Old integer inputs still roll to the same float.
    assert map_identity("fx", factors, {"lot": 10}) == dict(after="fx(10.0)")
    assert map_identity("fx", factors, {"lot": True}) == dict(problem="lot · expected float")
    assert map_identity("fx", factors, {"lot": 10**400}) == dict(
        problem="lot · outside float range"
    )
    assert map_identity("fx", {}, {}) == dict(problem="disabled")


def install_library(db):
    """Publish prices v2 while keeping v3 as head and v1 as a rollback candidate.

    :param db: Isolated local configuration store.
    :returns: None.
    """
    for name, text in [("prices", PRICES), ("nav", NAV)]:
        for index in range(1, 4):
            db.execute(
                "INSERT INTO template_versions VALUES(?,?,NULL,NULL,?,'author',?,'s','','')",
                (name + str(index), name, index, text if index == 2 else NEW),
            )
        db.execute("INSERT INTO template_groups VALUES(?,'',?,0)", (name, name + "3"))
        db.execute("INSERT INTO seed_publications VALUES(?,?)", (name, name + "2"))
    db.execute(
        "INSERT INTO template_versions VALUES('draft','nav','review','review',NULL,'author',?,'s','','')",
        (NAV,),
    )
    db.execute(
        """INSERT INTO config_reviews(pr,template,version,branch,owner,revision)
        VALUES(7,'nav','draft','review','author',1)"""
    )
    db.execute(
        """INSERT INTO review_rounds(pr,revision,base,stamp,source,activate)
        VALUES(7,1,'nav3','old',?,1)""",
        (NAV.replace(".publish\n", ".legacy\n"),),
    )


def test_check_publication(tmp_path):
    """Trace distinct future days, paused parents and a missing trial through both services.

    :param tmp_path: Private configuration and runtime journals.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, review_publication))


async def review_publication(wire, engine, host):
    """Compare an old publication as an author, duty operator and scoped reviewer.

    :param wire: Private RPC transport.
    :param engine: Private market ledger.
    :param host: Private price node.
    :returns: None.
    """
    async with open_monitor(wire) as desk:
        db = desk.service.db
        install_library(db)
        for i, (template, source) in enumerate(
            [
                ("prices", "local"),
                ("prices", "backup"),
                ("prices", "vendor"),
                ("prices", "no-credentials"),
                ("prices", "stopped"),
                ("nav", "accounting"),
                ("nav", "missing"),
                ("nav", "offline"),
                ("other", "fx"),
            ]
        ):
            day = "2026-02-10" if source == "vendor" else "2026-02-09"
            seed = make_seed(wire.root)
            group = f'{template}("UK", "{source}")'
            seeder = replace(
                seed.tasks[0],
                key=InstanceKey(group + ".seeder", seed.as_of_date),
                task_id="seeder",
                initial_state=TaskState.PAUSED if source == "stopped" else TaskState.INITIALIZED,
            )
            engine.submit_batch(
                "desk." + source,
                replace(
                    seed, task_group_template_id=template, task_group_id=group, tasks=(seeder,)
                ),
            )
            if source != "offline":
                info = dict(
                    parameters={}
                    if source in ("missing", "no-credentials")
                    else dict(book="UK", source=source),
                    template=template,
                    target=day,
                    scope=[""],
                    runtime_source=engine.source,
                )
                db.execute(
                    "INSERT INTO seed_runs VALUES(?,?,NULL,?,'accepted','f',NULL)",
                    (source, str(i), json.dumps(info)),
                )
        query = dict(template="prices", source=NEW)
        rev = engine.read_revision()
        output = await desk.post("config/impact", json=query)
        assert output.status_code == 200, output.text
        data = output.json()
        assert data["official"] == 2 and data["before"]["identity_parameters"] == ["book", "source"]
        assert data["after"]["task_names"] == ["close", "seeder"]
        assert {r["version"] for r in data["references"]} == {"draft", "nav2"}
        assert [r["task"] for r in data["references"] if r["pr"] == 7] == ["legacy"]
        assert [r["task"] for r in data["references"] if r["branch"] and not r["pr"]] == ["publish"]
        future = data["runtime"]["future"]
        assert sum(item.get("conflict") == "confirmed" for item in future) == 2
        assert sum(item.get("conflict") == "possible" for item in future) == 1
        assert all("conflict" not in item for item in future if item.get("day") == "2026-02-10")
        assert any(
            item.get("targets") and item["targets"][0]["target"] == 'prices("UK").publish'
            for item in future
        )
        assert {item["problem"] for item in future if "problem" in item} == {
            "missing_source",
            "book · missing, source · missing",
            "unverified",
        }
        assert engine.read_revision() == rev and '"submission"' not in output.text
        author = issue_header(desk.service.store, "author", ["task_group_config_edit"])
        private = (
            await desk.post(
                "config/impact", json=dict(template="prices", source="bad:["), headers=author
            )
        ).json()
        assert (
            private["observation"] == "restricted"
            and "runtime" not in private
            and private["after"]["error"]
        )
        wire.drop.add("/v1/management/template-impact")
        offline = await desk.post("config/impact", json=dict(template="prices", source=""))
        assert offline.json()["observation"] == "offline"
        assert (await desk.post("config/impact", json=dict(template="missing"))).status_code == 404


def test_handle_empty_library(tmp_path):
    """Do not substitute a newer head while the operator inspects activation.

    :param tmp_path: Private local publication database.
    :returns: None.
    """
    asyncio.run(run_scenario(tmp_path, inspect_draft))


async def inspect_draft(wire, engine, host):
    """Cover an unavailable bridge, hidden folder and concurrent publication.

    :param wire: Private HTTP service pair.
    :param engine: Private scheduler.
    :param host: Execution host.
    :returns: None.
    :raises ProtocolError: The simulated offline reader fails during a concurrent activation.
    """
    async with open_monitor(wire) as desk:
        db = desk.service.db
        install_library(db)
        db.execute(
            "UPDATE template_versions SET source=? WHERE version='prices2'",
            ("enabled: (False)  # London holiday",),
        )
        db.commit()
        response = await desk.post("config/status", json={})
        assert response.status_code == 200, response.text
        versions = response.json()["files"]
        assert {file["template"] for file in versions if file["disabled"]} == {"prices"}
        db.execute("INSERT INTO template_folders VALUES('market','','market','market','s')")
        db.execute("UPDATE template_groups SET folder_id='market' WHERE template='prices'")
        db.execute("DELETE FROM seed_publications WHERE template='prices'")
        local = DeskIdentity(
            principal="market",
            rights=[],
            folders=dict(market=["task_group_config_view", "task_execute"]),
        )
        item = ConfigRequest(template="prices")
        result = await inspect_impact(db, local, item, None)
        assert (
            result["observation"] == "offline"
            and result["official"] is None
            and result["before"] == {}
            and not result["references"]
        )
        db.execute(
            "UPDATE template_versions SET source=? WHERE version='prices3'",
            ("x: groups.prices().q\n" * 302,),
        )
        assert (await inspect_impact(db, local, item, None))["truncated"]

        async def switch_publication(path):
            """Emulate a reviewer publishing while the network request was in flight.

            :param path: Management observation path.
            :returns: Empty list of future links.
            """
            db.execute("INSERT INTO seed_publications VALUES('prices','prices1')")
            return dict(parents=[])

        with pytest.raises(ProtocolError, match="main_changed"):
            await inspect_impact(db, local, item, switch_publication)

        async def lose_connection(path):
            """Publish a different book while the Scheduler fails to return live usage.

            :param path: Requested observation path.
            :returns: No observation.
            :raises ProtocolError: The Scheduler lost its connection during the change.
            """
            db.execute("UPDATE seed_publications SET version='prices3' WHERE template='prices'")
            raise ProtocolError("scheduler_unavailable", 503)

        with pytest.raises(ProtocolError, match="main_changed"):
            await inspect_impact(db, local, item, lose_connection)
