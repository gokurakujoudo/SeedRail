"""Check reuse of source analysis independently of grants and live Scheduler observations."""

import asyncio

from config_examples import make_change, open_market, send_action
from management_examples import issue_header
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_management.config import reference_scan, template_impact
from seedrail_management.config.impact_cache import SourceCache


def test_scope_local_dependencies(tmp_path):
    """Show same-file references only for the group that declares the upstream task.

    :param tmp_path: Empty Management library with two identical draft sources.
    :returns: None.
    """

    async def inspect_drafts():
        """Check line numbers and prevent cache reuse across local and external names.

        :returns: None.
        """
        source = (
            'tasks.close.argv: ["prices", "tasks.ignored"]\n'
            "tasks.nav.depends: tasks.close & \\\n"
            "    tasks.positions(required=status.Success)  # tasks.ignored\n"
            "seeder.depends: tasks.nav\n"
            "tasks.fx.depends: groups.fx().close\n"
        )
        async with open_market(tmp_path) as desk:
            for template in ("earlier", "pricing", "later"):
                await send_action(desk, "create_template", make_change(template))
                await send_action(
                    desk, "save_as", make_change(template, branch="nav", source=source)
                )
            for template in ("pricing", "earlier", "later", "pricing"):
                data = await send_action(desk, "impact", dict(template=template))
                assert [(h["template"], h["line"], h["task"]) for h in data["references"]] == [
                    (template, 2, "close"),
                    (template, 3, "positions"),
                    (template, 4, "nav"),
                ]

    asyncio.run(inspect_drafts())


def test_bound_cache():
    """Keep hot entries when a third file exceeds the available capacity.

    :returns: None.
    """
    cache = SourceCache[int](2)
    for i in (1, 2, 1, 3):
        key, value = cache.read_source("prices", str(i))
        if value is None:
            cache.store_result(key, i)
    assert [cache.read_source("prices", str(i))[1] for i in (1, 2, 3)] == [1, None, 3]


def test_reuse_analysis(tmp_path, monkeypatch):
    """Keep only stable declarations and lexical positions across impact requests.

    :param tmp_path: Empty local Management library.
    :param monkeypatch: Count interpreter, scanner and live observation calls.
    :returns: None.
    :raises ProtocolError: The injected timeout escaped the impact report.
    """
    inspections = []
    scanned = []
    observations = []
    scan = reference_scan.find_references

    def count_previews(template, source):
        """Record declarations read through the interpreter boundary.

        :param template: Selected group.
        :param source: Proposed text.
        :returns: Declared task names.
        :raises ProtocolError: The first attempt to inspect a draft times out.
        """
        inspections.append((template, source))
        if source == "retry" and inspections.count((template, source)) == 1:
            raise ProtocolError("preview_timeout", 503)
        return dict(enabled=True, task_names=[source])

    def count_scans(source, template, *, local):
        """Count actual tokenization work.

        :param source: Text of a visible version.
        :param template: Referenced group.
        :param local: Whether to include same-group task expressions.
        :returns: Matching positions in the given file.
        """
        scanned.append((template, source))
        return scan(source, template, local=local)

    async def read_live(path):
        """Return evidence with a unique observation number.

        :param path: Authorized Scheduler request.
        :returns: Fresh observations with no pending continuations.
        """
        observations.append(path)
        return dict(parents=[], observed_at=len(observations))

    async def check_updates():
        """Scan twice, then update the draft and narrow operator access.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            desk.service.config_service.impact_reader = read_live
            headers = issue_header(desk.store, "trader", ["task_group_config_view", "task_execute"])
            first = "tasks.nav.depends: groups.pricing().close"
            await send_action(desk, "create_template", make_change())
            draft = await send_action(
                desk, "save_as", make_change("nav", branch="nav", source=first)
            )
            request = dict(template="pricing", source="close")
            before = await send_action(desk, "impact", request, headers)
            count = len(scanned)
            repeated = await send_action(desk, "impact", request, headers)
            assert before["runtime"]["observed_at"] == 1
            assert repeated["runtime"]["observed_at"] == 2
            assert repeated["references"] == before["references"]
            assert inspections == [("pricing", "close")]
            assert len(scanned) == count and ("pricing", first) in scanned
            changed = "\n" + first.replace("close", "open")
            edited = await send_action(desk, "save", make_change("nav", **draft, source=changed))
            update = await send_action(desk, "impact", request)
            assert "runtime" not in update
            assert scanned[count:] == [("pricing", changed)]
            (hit,) = update["references"]
            assert (hit["line"], hit["task"], hit["stamp"]) == (2, "open", edited["stamp"])
            saved = await send_action(
                desk, "save", make_change("nav", **edited, source=changed, note="verified")
            )
            updated = await send_action(desk, "impact", request)
            assert updated["references"][0]["stamp"] == saved["stamp"] != edited["stamp"]
            assert scanned[count:] == [("pricing", changed)]
            assert len(inspections) == 1
            with desk.store.db as db:
                db.execute("INSERT INTO template_folders VALUES('uk','','UK','uk','s')")
                db.execute("UPDATE template_groups SET folder_id='uk' WHERE template='pricing'")
                db.execute(
                    """UPDATE principals SET rights='{"principal":"trader","rights":[],
                    "folders":{"uk":["task_group_config_view"]}}' WHERE name='trader'"""
                )
            restricted = await send_action(desk, "impact", request, headers)
            assert not restricted["references"] and "runtime" not in restricted
            assert len(observations) == 2
            retry = dict(template="pricing", source="retry")
            assert (await send_action(desk, "impact", retry))["after"]["error"] == "preview_timeout"
            assert (await send_action(desk, "impact", retry))["after"]["task_names"] == ["retry"]
            other = await send_action(desk, "impact", dict(template="nav", source="close"))
            assert not other["references"] and inspections[-1] == ("nav", "close")

    monkeypatch.setattr(template_impact, "run_preview", count_previews)
    monkeypatch.setattr(reference_scan, "find_references", count_scans)
    asyncio.run(check_updates())
