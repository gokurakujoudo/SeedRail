"""Exercise historical imports, branch isolation and revocation during simulation."""

import asyncio

from config_examples import make_change, open_market, send_action
from scenarios.template_scenario import ROLLOVER
from seedrail_management.config import config_service


def test_compare_archives(tmp_path):
    """Allow a researcher to read imported main versions without changing production.

    :param tmp_path: Private library.
    :returns: None.
    """

    async def read_archives():
        """Distinguish importing read-only records from publishing a draft.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            imported = make_change(official=5, source=ROLLOVER)
            assert (await desk.post("import", json=imported)).status_code == 403
            for number in [5, 8]:
                raw = ROLLOVER.replace("exchange", f"feed{number}")
                args = make_change(official=number, source=raw)
                record = await send_action(desk, "import", args, desk.admin)
                view = await send_action(
                    desk, "read", dict(template="pricing", **record), desk.read
                )
                assert view["source"] == raw and view["branch"] is None
                assert (
                    await desk.post("delete", json=make_change(**record), headers=desk.admin)
                ).status_code == 403
            catalog = await send_action(desk, "status", headers=desk.read)
            assert [r["official"] for r in catalog["versions"]] == [8, 5]
            assert catalog["files"][0]["head"] is None and catalog["files"][0]["active"] is False
            assert (await desk.post("import", json=imported, headers=desk.admin)).json()[
                "code"
            ] == "official_exists"
            for values in [dict(branch="test", official=6), {}, dict(version="other", official=6)]:
                msg = make_change(source=ROLLOVER, **values)
                assert (await desk.post("import", json=msg, headers=desk.admin)).status_code == 422
            copied = await send_action(desk, "save_as", make_change(**record, branch="伦敦"))
            assert (await send_action(desk, "read", dict(template="pricing", **copied)))[
                "source"
            ] == raw
            assert (await desk.post("preview", json=dict(template="pricing", **copied))).json()[
                "code"
            ] == "date_required"
            case = dict(
                template="pricing", day="2026-02-09", parameters={"portfolio": "HK"}, **copied
            )
            result = await send_action(desk, "preview", case, desk.read)
            assert result["preview"]["group"] == "pricing.HK"
            assert result["preview"]["parameters"]["source"] == "feed8"
            disabled = await send_action(
                desk,
                "save_as",
                make_change(**copied, branch="休市", source=raw + "\nenabled: False\n"),
            )
            assert not (await send_action(desk, "check", dict(template="pricing", **disabled)))[
                "enabled"
            ]

    asyncio.run(read_archives())


def test_revoke_during_preview(tmp_path, monkeypatch):
    """Reject results after revocation or concurrent edits while another group stays writable.

    :param tmp_path: Private library.
    :param monkeypatch: Pause only the interpreter boundary.
    :returns: None.
    """

    async def pause_preview():
        """Drive the race with explicit events rather than wall-clock sleeps.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            row = await send_action(desk, "save_as", make_change(branch="港股", source=ROLLOVER))
            for revoke in (False, True):
                started = asyncio.Event()
                release = asyncio.Event()

                async def hold_preview(*args, started=started, release=release, **kwargs):
                    """Hold the evaluator until a conflicting change completes.

                    :param started: Notify the competing writer.
                    :param release: Wait for the competing writer.
                    :param args: Evaluation entry point.
                    :param kwargs: Single-file inputs.
                    :returns: Simulated metadata.
                    """
                    started.set()
                    await release.wait()
                    return {"enabled": True}

                with monkeypatch.context() as patch:
                    patch.setattr(config_service.asyncio, "to_thread", hold_preview)
                    running = asyncio.create_task(
                        desk.post("check", json=dict(template="pricing", **row))
                    )
                    await asyncio.wait_for(started.wait(), 3)
                    if revoke:
                        with desk.store.db:
                            desk.store.db.execute(
                                """UPDATE principals SET rights='{"principal":"alice","rights":["view"]}' WHERE name='alice'"""
                            )
                    else:
                        await send_action(
                            desk, "save_as", make_change("nav", branch="港股", source="draft")
                        )
                        row = await send_action(desk, "save", make_change(**row, source="other"))
                    release.set()
                    response = await running
                    assert response.json()["code"] == (
                        "grants_changed" if revoke else "version_changed"
                    )

    asyncio.run(pause_preview())
