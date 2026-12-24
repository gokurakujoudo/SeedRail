"""Exercise separate responsibilities across two trading desks."""

import asyncio

import pytest
from config_examples import make_change, open_market, send_action
from management_examples import issue_header
from review_examples import grant_reviewer, propose_prices, reject_action
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_management.identity.folder_access import DeskIdentity
from seedrail_management.management_command import parse_grants
from seedrail_management.reviews.folder_policy import resolve_policy


def test_limit_account_administration(tmp_path):
    """Keep account maintenance separate from order entry and approval.

    :param tmp_path: Isolated journal.
    :returns: None.
    """

    async def check_account():
        """Reject implicit template access and publication.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            admin = issue_header(desk.store, "accounts", ["task_view"])
            await reject_action(desk, "status", {}, "permission_denied", admin)

    asyncio.run(check_account())


def test_freeze_publication_choice(tmp_path):
    """Prevent a merger from changing approved publication terms.

    :param tmp_path: Isolated review database.
    :returns: None.
    """

    async def approve_prices():
        """Let the author merge a reviewed change without separate activation rights.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            _, ref = await propose_prices(desk)
            voter = grant_reviewer(desk)
            await send_action(desk, "approve", make_change(**ref), voter)
            await reject_action(
                desk,
                "merge_review",
                make_change(**ref, activate=False),
                "activation_frozen",
                desk.admin,
            )
            author = issue_header(desk.store, "alice", ["task_group_config_edit"])
            await send_action(desk, "merge_review", make_change(**ref), author)
            assert (await send_action(desk, "status", headers=author))["files"][0]["active"]

    asyncio.run(approve_prices())


def test_enforce_root_boundaries(tmp_path):
    """Keep a market editor within the authorized desk after a rename.

    :param tmp_path: Isolated template database.
    :returns: None.
    """
    with pytest.raises(ValueError):
        parse_grants("admin", "audit")
    with pytest.raises(ValueError):
        parse_grants("user", "audit@uk")
    with pytest.raises(ValueError):
        DeskIdentity(principal="broker", rights=[], folders={"uk": ["audit"]})

    async def rename_desk():
        """Deny access to direct references and receipts after grant reassignment.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            from seedrail_management.config.config_models import ConfigRequest

            library = desk.service.config_service.library
            library.apply_change(
                "installer",
                "create_folder",
                ConfigRequest(request_id="bootstrap", parent_id="", name="Test desk"),
            )
            req = make_change(name="Operations", parent_id="")
            folder = await send_action(desk, "create_folder", req)
            assert await send_action(desk, "receipt", dict(request_id=req["request_id"])) == folder
            with pytest.raises(ProtocolError):
                resolve_policy(desk.store.db, "deleted")
            a, b = [
                (await send_action(desk, "create_folder", make_change(name=n, parent_id="")))[
                    "folder_id"
                ]
                for n in ("London", "Asia")
            ]

            def issue_market(name, rights):
                """Issue a desk-specific token.

                :param name: Trader login.
                :param rights: Scoped grant list.
                :returns: Authentication header.
                """
                return {
                    "Authorization": "Bearer " + desk.store.set_access(parse_grants(name, rights))
                }

            editor = issue_market("uk", "task_group_config_edit@" + a)
            body = make_change(folder_id=a)
            await send_action(desk, "create_template", body, editor)
            catalog = await send_action(desk, "status", headers=editor)
            assert len(catalog["folders"]) == len(catalog["files"]) == 1
            row = catalog["files"][0]
            rename = make_change("", folder_id=a, stamp=catalog["folders"][0]["stamp"], name="UK")
            await reject_action(
                desk,
                "rename_folder",
                rename,
                "permission_denied",
                issue_market(
                    "risk", f"task_group_config_approval@{a},task_group_config_approval@{b}"
                ),
            )
            await send_action(desk, "rename_folder", rename, editor)
            assert (await send_action(desk, "status", headers=editor))["files"] == [row]
            assert (
                await send_action(desk, "receipt", dict(request_id=body["request_id"]), editor)
            )["version"] == row["head"]
            editor = issue_market("uk", "task_group_config_edit@" + b)
            assert not (await send_action(desk, "status", headers=editor))["files"]
            await reject_action(
                desk,
                "read",
                dict(template="pricing", version=row["head"]),
                "permission_denied",
                editor,
            )
            await reject_action(
                desk, "receipt", dict(request_id=body["request_id"]), "permission_denied", editor
            )

    asyncio.run(rename_desk())


def test_revise_activation(tmp_path):
    """Require another vote after changing the approved publication choice.

    :param tmp_path: Pricing configuration library.
    :returns: None.
    """

    async def merge_without_publication():
        """Retain the active quote version until a separate reviewed switch.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            body, ref = await propose_prices(desk)
            voter = grant_reviewer(desk)
            activate = make_change(head=body["base"], active=True, sequence=0)
            await send_action(desk, "publish", activate, voter)
            assert (await send_action(desk, "publish", activate, voter))["sequence"] == 1
            await reject_action(
                desk, "publish", dict(activate, request_id="late"), "main_changed", voter
            )
            await send_action(desk, "approve", make_change(**ref), voter)
            update = dict(body, **ref, request_id="next", activate=False)
            no_choice = update.copy()
            del no_choice["activate"]
            await reject_action(desk, "submit_review", no_choice, "activation_required")
            current = await send_action(desk, "submit_review", update)
            assert not (await send_action(desk, "review", current))["approvals"]
            await send_action(desk, "approve", make_change(**current), voter)
            other = issue_header(desk.store, "dealer", ["task_group_config_edit"])
            await reject_action(
                desk, "merge_review", make_change(**current), "permission_denied", other
            )
            await send_action(desk, "merge_review", make_change(**current), voter)
            f = (await send_action(desk, "status"))["files"][0]
            assert f["published"] == body["base"] != f["head"]
            await reject_action(
                desk,
                "publish",
                make_change(head="stale", version=body["base"], active=True, sequence=1),
                "main_changed",
                voter,
            )
            for i, version in enumerate([f["head"], body["base"]], 1):
                await send_action(
                    desk,
                    "publish",
                    make_change(head=f["head"], version=version, active=True, sequence=i),
                    voter,
                )
                assert (await send_action(desk, "status"))["files"][0]["published"] == version

    asyncio.run(merge_without_publication())
