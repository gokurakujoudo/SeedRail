"""Keep destructive transitions bound to the reviewed source and business file."""

import asyncio
import sqlite3

import pytest
from config_examples import make_change, open_market, send_action
from management_examples import issue_header
from review_examples import DISABLED_GROUP, grant_reviewer, propose_prices, reject_action
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_management.identity.access_store import DeskIdentity
from seedrail_management.reviews.review_actions import apply_review
from seedrail_management.reviews.review_inputs import ReviewInput


def test_revise_and_delete_prices(tmp_path):
    """Preserve discussion across replacements and combined branch deletion.

    :param tmp_path: Private market data directory.
    :returns: None.
    """

    async def revise_prices():
        """Try out-of-date writes by several portfolio owners.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            submit, ref = await propose_prices(desk)
            draft = {k: submit[k] for k in ("version", "stamp")}
            voter = grant_reviewer(desk)
            await reject_action(desk, "review", dict(pr=999), "unknown_review")
            await reject_action(desk, "approve", ref, "request_id_required", voter)
            await reject_action(desk, "submit_review", submit, "branch_owner_required", desk.bob)
            for changes, code in [
                ({"base": "wrong"}, "review_changed"),
                ({"stamp": ""}, "review_changed"),
                ({"title": ""}, "review_description_required"),
                ({}, "review_exists"),
            ]:
                await reject_action(desk, "submit_review", submit | make_change(**changes), code)
            await reject_action(
                desk, "submit_review", submit | dict(reason="new"), "request_changed"
            )
            await reject_action(
                desk, "close_review", make_change(**ref), "branch_owner_required", desk.bob
            )
            await reject_action(
                desk, "comment", make_change(**ref, message="OK"), "permission_denied", desk.read
            )
            for fields, code in [
                ({}, "comment_required"),
                ({"message": "Why?", "line": 3}, "invalid_position"),
                ({"message": "Why?", "side": "after", "line": 200}, "invalid_position"),
            ]:
                await reject_action(desk, "comment", make_change(**ref, **fields), code, voter)
            await send_action(
                desk, "comment", make_change(**ref, message="Check London cut-off"), desk.bob
            )
            await send_action(
                desk, "comment", make_change(**ref, message="Holiday?", side="after", line=3), voter
            )
            await send_action(desk, "approve", make_change(**ref), voter)
            await reject_action(desk, "retry_checks", make_change(**ref), "checks_not_failed")
            old = make_change(**ref, **draft)
            changed = await send_action(
                desk, "save", make_change(**draft, source=DISABLED_GROUP + "\n")
            )
            report = await send_action(desk, "review", ref)
            assert report["blockers"] == ["pending_update"] and not report["approvals"]
            await reject_action(desk, "approve", make_change(**ref), "review_changed", voter)
            await reject_action(
                desk, "merge_review", make_change(**ref), "merge_blocked", desk.admin
            )
            other, _ = await propose_prices(desk, "tokyo")
            await reject_action(desk, "submit_review", other | make_change(**ref), "review_changed")
            current = await send_action(
                desk, "submit_review", make_change(**changed, base=submit["base"], **ref)
            )
            assert current == dict(pr=ref["pr"], revision=2)
            await reject_action(desk, "delete", old, "version_changed")
            for expected in [ref, {}]:
                await reject_action(
                    desk, "delete", make_change(**changed, **expected), "confirm_review_close"
                )
            await send_action(desk, "delete", make_change(**changed, **current))
            closed = await send_action(desk, "review", ref)
            assert closed["state"] == "closed"
            assert closed["rounds"][0]["events"][1]["data"]["context"] == "enabled: False"
            assert closed["rounds"][1]["events"][-1]["action"] == "delete_branch"
            _, again = await propose_prices(desk)
            assert again["pr"] != ref["pr"]
            await send_action(desk, "close_review", make_change(**again))
            assert len((await send_action(desk, "status"))["versions"]) == 3

    asyncio.run(revise_prices())


def test_merge_transaction(tmp_path):
    """Simulate deletion failure after main insertion, then recover a lost HTTP response.

    :param tmp_path: Temporary library.
    :returns: None.
    """

    async def merge_quotes():
        """Verify the old head, votes, branch and receipt survive a rollback.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            submit, ref = await propose_prices(desk)
            alice = issue_header(
                desk.store,
                "alice",
                [
                    "task_group_config_edit",
                    "task_group_config_approval",
                ],
            )
            stale = DeskIdentity(principal="alice", rights=frozenset({"audit"}))
            with pytest.raises(ProtocolError, match="grants_changed"):
                apply_review(
                    desk.service.config_service.library,
                    stale,
                    "approve",
                    ReviewInput(**make_change(**ref)),
                )
            await reject_action(desk, "approve", make_change(**ref), "author_vote", alice)
            voter = grant_reviewer(desk)
            vote = make_change(**ref)
            await send_action(desk, "approve", vote, voter)
            assert (
                await send_action(desk, "receipt", dict(request_id=vote["request_id"]), voter)
                == ref
            )
            await reject_action(
                desk, "merge_review", make_change(**ref), "permission_denied", desk.read
            )
            db = desk.store.db
            db.execute(
                "CREATE TRIGGER keep_draft BEFORE DELETE ON template_versions BEGIN SELECT RAISE(IGNORE); END"
            )
            request = make_change(**ref)
            await reject_action(desk, "merge_review", request, "review_changed", alice)
            db.execute("DROP TRIGGER keep_draft")
            db.execute(
                "CREATE TRIGGER disk_full BEFORE INSERT ON template_receipts BEGIN SELECT RAISE(ABORT,'disk full'); END"
            )
            with pytest.raises(sqlite3.IntegrityError):
                apply_review(
                    desk.service.config_service.library,
                    desk.store.check_identity(alice["Authorization"]),
                    "merge_review",
                    ReviewInput(**request),
                )
            db.execute("DROP TRIGGER disk_full")
            status = await send_action(desk, "status", headers=alice)
            assert len(status["versions"]) == 2 and status["files"][0]["head"] == submit["base"]
            receipt = await send_action(desk, "merge_review", request, alice)
            assert (
                receipt["official"] == 2
                and await send_action(desk, "merge_review", request, alice) == receipt
            )
            assert (await send_action(desk, "review", ref, alice))["blockers"] == ["merged"]
            await reject_action(desk, "approve", make_change(**ref), "review_changed", voter)

    asyncio.run(merge_quotes())


def test_recheck_competing_proposals(tmp_path):
    """Refresh clean peers only, leaving unsubmitted changes and unrelated groups untouched.

    :param tmp_path: Private price library.
    :returns: None.
    """

    async def compare_feeds():
        """Advance main while two open proposals are in different editing states.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            _, first = await propose_prices(desk)
            _, peer = await propose_prices(desk, "New York")
            dirty, waiting = await propose_prices(desk, "Singapore")
            voter = grant_reviewer(desk)
            for ref in [first, peer, waiting]:
                await send_action(desk, "approve", make_change(**ref), voter)
            await send_action(
                desk,
                "save",
                make_change(version=dirty["version"], stamp=dirty["stamp"], source="unfinished"),
            )
            await send_action(desk, "merge_review", make_change(**first), desk.admin)
            report = await send_action(desk, "review", peer)
            assert report["revision"] == 2 and not report["approvals"]
            assert report["checks"] == "passed" and report["official"] == 2
            pending = await send_action(desk, "review", waiting)
            assert pending["revision"] == 1 and pending["pending_update"]
            assert pending["latest"]["official"] == 2 and pending["official"] == 1
            assert not pending["approvals"]

    asyncio.run(compare_feeds())
