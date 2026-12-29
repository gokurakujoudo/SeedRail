"""Exercise main creation, branch isolation and revocation during simulation."""

import asyncio

from config_examples import make_change, open_market, send_action
from scenarios.template_scenario import ROLLOVER
from seedrail_management.config import config_service


def test_import_market(tmp_path):
    """Import a price feed once and keep its initial main inactive.

    :param tmp_path: Private library.
    :returns: None.
    """

    async def import_prices():
        """Fork the imported source and verify that retries never replace main.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            raw = ROLLOVER.replace("exchange", "feed8")
            imported = make_change("", source=raw, folder_id="")
            assert (await desk.post("import", json=imported, headers=desk.read)).status_code == 403
            result = await send_action(desk, "import", imported, desk.admin)
            assert result == await send_action(desk, "import", imported, desk.admin)
            assert result["template"] == "pricing"
            view = await send_action(desk, "read", result, desk.read)
            assert view["source"] == raw and view["branch"] is None
            record = {key: result[key] for key in ("version", "stamp")}
            for action in ("delete", "save"):
                msg = make_change(**record, source=ROLLOVER)
                assert (await desk.post(action, json=msg, headers=desk.admin)).status_code == 403
            catalog = await send_action(desk, "status", headers=desk.read)
            assert [r["official"] for r in catalog["versions"]] == [1]
            assert catalog["files"][0]["head"] == record["version"]
            assert catalog["files"][0]["active"] is False
            retry = make_change(source=ROLLOVER)
            assert (await desk.post("import", json=retry, headers=desk.admin)).status_code == 409
            for values in [dict(branch="test"), dict(official=6), dict(version="other")]:
                msg = make_change(source=ROLLOVER, **values)
                assert (await desk.post("import", json=msg, headers=desk.admin)).status_code == 422
            wrong = make_change("nav", source=raw)
            assert (await desk.post("import", json=wrong, headers=desk.admin)).status_code == 422
            assert await send_action(desk, "status", headers=desk.read) == catalog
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
            assert result["preview"]["group"] == 'pricing("HK")'
            assert result["preview"]["parameters"]["source"] == "feed8"
            disabled = await send_action(
                desk,
                "save_as",
                make_change(**copied, branch="休市", source=raw + "\nenabled: False\n"),
            )
            assert not (await send_action(desk, "check", dict(template="pricing", **disabled)))[
                "enabled"
            ]

    asyncio.run(import_prices())


def test_protect_open_drafts(tmp_path):
    """Prevent an administrator from replacing main for a group with open drafts.

    :param tmp_path: Isolated template and account storage.
    :returns: None.
    :raises AssertionError: The import replaced a draft or changed its main.
    """

    async def preserve_drafts():
        """Check the same group after a rejected unnumbered import.

        :returns: None.
        :raises AssertionError: A conflicting import changed the library.
        """
        async with open_market(tmp_path) as desk:
            await send_action(desk, "save_as", make_change(branch="香港", source=ROLLOVER))
            before = await send_action(desk, "status")
            reply = await desk.post("import", json=make_change(source=ROLLOVER), headers=desk.admin)
            assert reply.json()["code"] == "template_exists"
            assert await send_action(desk, "status") == before

    asyncio.run(preserve_drafts())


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
                                """UPDATE principals SET rights='{"principal":"alice","rights":["task_view"]}' WHERE name='alice'"""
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
