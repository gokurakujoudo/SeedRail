"""Verify that formatting inspects the editor buffer and never saves a branch."""

import asyncio

from config_examples import make_change, open_market, send_action
from scenarios.template_scenario import ROLLOVER


def test_format_editable_branch(tmp_path):
    """Limit text layout to an authorized editor's current branch.

    :param tmp_path: Private library for the London feed.
    :returns: None.
    :raises AssertionError: Formatting persisted text, leaked input or accepted a stale branch.
    """

    async def inspect_draft():
        """Format unsaved local text, including a syntax error, without touching main.

        :returns: None.
        :raises AssertionError: Formatting allowed an invalid or unauthorized draft.
        """
        async with open_market(tmp_path) as desk:
            row = await send_action(desk, "save_as", make_change(branch="London", source=ROLLOVER))
            draft = dict(template="pricing", **row, source='tasks.london.argv:["prices","LSE"]')
            for header in [desk.read, desk.bob]:
                assert (await desk.post("format", json=draft, headers=header)).status_code == 403
            main = next(v for v in (await send_action(desk, "status"))["versions"] if v["official"])
            fixed = dict(draft, version=main["version"], stamp=main["stamp"])
            assert (await desk.post("format", json=fixed)).status_code == 403
            damaged = dict(draft, source="tasks.london.argv: [")
            assert (await send_action(desk, "format", damaged)) == {"issue": "syntax", "line": 1}
            result = await send_action(desk, "format", draft)
            assert result["source"].strip() == 'tasks.london.argv: ["prices", "LSE"]'
            assert (await send_action(desk, "read", draft))["source"] == ROLLOVER
            for changes, code in [
                (dict(source='password: "database"'), "sensitive_configuration"),
                (dict(source="x" * 262145), "unsupported_config_text"),
                (dict(stamp="stale"), "version_changed"),
            ]:
                reply = await desk.post("format", json=draft | changes)
                assert reply.json()["code"] == code

    asyncio.run(inspect_draft())
