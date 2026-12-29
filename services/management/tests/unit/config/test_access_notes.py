"""Limit expected input names to approved manuals and exact pricing revisions."""

import asyncio
from pathlib import Path

import pytest
from config_examples import make_change, open_market, send_action
from pydantic import ValidationError
from scenarios.template_scenario import PRICING
from seedrail_management.config.config_models import AccessNote, ManagementSettings
from seedrail_management.identity.folder_access import DeskIdentity

NOTE = dict(
    template="pricing",
    version="abc",
    folder_id="",
    task="prices",
    tags=["UK"],
    alias="LondonQuotes",
    team="London Market Data",
    manual="Pricing",
    revision=4,
    manual_folder="",
    verify="feed",
)


@pytest.mark.parametrize(
    "invalid",
    [
        {"alias": "access_token"},
        {"alias": "https://example.invalid"},
        {"manual": r"C:\credentials\keys"},
        {"team": "unsafe\nsecond line"},
        {"environment": "HOME"},
        {"tags": []},
        {"verify": "run"},
        {"revision": 0},
    ],
)
def test_reject_note_secrets(invalid: dict[str, object]) -> None:
    """Reject paths, free text actions and credential markers without echoing input.

    :param invalid: Invalid deployment settings.
    :returns: None.
    :raises AssertionError: A parser error echoes rejected content.
    """
    with pytest.raises(ValidationError) as error:
        AccessNote.model_validate(NOTE | invalid)
    assert "input_value=" not in str(error.value)


def test_read_pricing_notes(tmp_path: Path) -> None:
    """Resolve two deployments of the same program through the public preview route.

    :param tmp_path: Isolated service files.
    :returns: None.
    :raises AssertionError: A note crosses task, tag, folder, revision or permission boundaries.
    """

    async def preview_prices() -> None:
        """Issue requests from readers with different manual grants.

        :returns: None.
        :raises AssertionError: An unrelated declaration or an unexpected claim is visible.
        """
        async with open_market(tmp_path) as desk:
            folder = await send_action(
                desk, "create_folder", make_change("", name="Market", parent_id="")
            )
            market = folder["folder_id"]
            tagged = PRICING + "tasks.prices.tags: [portfolio]\n"
            main = await send_action(desk, "import", make_change(folder_id=market, source=tagged))
            request = dict(**main, day="2026-02-09", parameters={"portfolio": "UK"})
            empty = await send_action(desk, "preview", request, desk.read)
            assert empty["access_notes"] == []
            sessions = desk.service.sessions
            config = sessions.config.model_dump()
            london = dict(NOTE, version=main["version"], folder_id=market)
            boston = dict(london, tags=["US"], team="Boston", alias="USQuotes", revision=5)
            other = [
                dict(london, tags=["UK", "research"]),
                dict(london, template="different"),
                dict(london, task="other"),
                dict(london, folder_id=""),
                dict(london, version="another"),
                dict(london, manual_folder="removed"),
            ]
            config["access_notes"] = [london, boston, *other]
            sessions.config = ManagementSettings.model_validate(config)
            expected = dict(
                task="prices",
                tags=["UK"],
                alias="LondonQuotes",
                team="London Market Data",
                manual="Pricing",
                revision=4,
                verify="feed",
                official=1,
            )
            uk = await send_action(desk, "preview", request, desk.read)
            assert uk["access_notes"] == [expected]
            us = dict(request, parameters={"portfolio": "US"})
            report = await send_action(desk, "preview", us, desk.read)
            assert report["access_notes"] == [
                dict(expected, tags=["US"], team="Boston", alias="USQuotes", revision=5)
            ]
            draft = await send_action(
                desk, "save_as", make_change(**main, branch="Backup", source=tagged)
            )
            fork = await send_action(desk, "preview", request | draft, desk.read)
            assert fork["access_notes"] == []
            denied = await desk.post("preview", json=request, headers=desk.ops)
            assert denied.status_code == 403 and "LondonQuotes" not in denied.text
            sessions.replace_grants(
                DeskIdentity(
                    principal="reader",
                    rights=frozenset(),
                    folders={market: frozenset({"task_group_config_view"})},
                )
            )
            limited = await send_action(desk, "preview", request, desk.read)
            assert limited["access_notes"] == [] and limited["preview"] == empty["preview"]
            config["access_notes"] = [london, dict(london, alias="Ambiguous")]
            sessions.config = ManagementSettings.model_validate(config)
            conflict = await send_action(desk, "preview", request, desk.admin)
            assert conflict["access_notes"] == []
            assert "LondonQuotes" not in str(list(desk.store.db.iterdump()))

    asyncio.run(preview_prices())
