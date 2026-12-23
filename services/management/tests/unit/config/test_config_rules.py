"""Prevent ambiguous names, stale writes and accidental credential retention."""

import asyncio

from config_examples import make_change, open_market, send_action


def test_validate_drafts(tmp_path):
    """Check storage and audit content after rejected edits.

    :param tmp_path: Disposable service data.
    :returns: None.
    """

    async def check_boundaries():
        """Try API requests that cannot be produced by a normal editor.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            for values, code in [
                (dict(branch="x"), "source_required"),
                (dict(branch="main", source="x"), "reserved_main"),
                (dict(branch="y", source="", official=4), "reserved_main"),
                (dict(branch="../other"), "invalid_config_name"),
                (dict(branch="pricing ", source="x"), "invalid_config_name"),
                (dict(branch="a", source="password: abc123"), "sensitive_configuration"),
                (dict(branch="a", source="\0"), "unsupported_config_text"),
                (dict(branch="a", source="a" * 262145), "unsupported_config_text"),
            ]:
                reply = await desk.post("save_as", json=make_change(**values))
                assert reply.json()["code"] == code
            assert (await desk.post("save_as", content=b"x" * 2097153)).status_code == 413
            assert (await desk.post("save_as", content=b"[]")).status_code == 422
            row = await send_action(desk, "save_as", make_change(branch="c", source=""))
            for action in ["save", "save_as"]:
                msg = make_change(version=row["version"], branch="other")
                assert (await desk.post(action, json=msg)).json()["code"] == "version_changed"
            for extra in [{}, dict(source="a", branch="edit"), dict(source="b", official=1)]:
                assert (await desk.post("save", json=make_change(**row, **extra))).json()[
                    "code"
                ] == "invalid_overwrite"
            assert "abc123" not in str(list(desk.store.db.iterdump()))

    asyncio.run(check_boundaries())
