"""Apply current policies without erasing earlier review evidence."""

import asyncio
import json

from config_examples import make_change, open_market, send_action
from management_examples import issue_header
from review_examples import grant_reviewer, propose_prices, reject_action


def test_move_london_prices(tmp_path):
    """Recompute approvals after moving a desk or changing an inherited field.

    :param tmp_path: Test-only library.
    :returns: None.
    """

    async def move_desk():
        """Check two-person control and the distinction between override and inheritance.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            _, ref = await propose_prices(desk)
            author = issue_header(desk.store, "alice", ["task_group_config_edit"])
            reviewer = grant_reviewer(desk)
            second = grant_reviewer(desk, "treasury")
            policy = issue_header(desk.store, "risk", ["task_group_config_approval"])
            archived = await send_action(
                desk, "create_folder", make_change(name="Old desk", parent_id=""), author
            )
            await send_action(desk, "delete_folder", make_change(**archived), author)
            await reject_action(
                desk,
                "folder_policy",
                dict(folder_id=archived["folder_id"]),
                "unknown_folder",
                policy,
            )
            await reject_action(
                desk, "set_policy", make_change(stamp="root"), "root_policy_required", policy
            )
            await reject_action(
                desk, "set_policy", make_change(stamp="bad"), "policy_changed", policy
            )
            await reject_action(
                desk, "set_policy", make_change(stamp="root"), "permission_denied", author
            )
            await send_action(desk, "approve", make_change(**ref), reviewer)
            await send_action(desk, "request_changes", make_change(**ref), second)
            assert (await send_action(desk, "review", ref, policy))["blockers"] == [
                "changes_requested"
            ]
            await send_action(desk, "withdraw", make_change(**ref), second)
            assert not (await send_action(desk, "review", ref, policy))["blockers"]
            await send_action(desk, "request_changes", make_change(**ref), second)
            europe = await send_action(
                desk, "create_folder", make_change(name="EU", parent_id=""), author
            )
            london = await send_action(
                desk, "create_folder", make_change(name="UK", parent_id=""), author
            )
            eu, uk = europe["folder_id"], london["folder_id"]
            await send_action(desk, "set_policy", make_change(folder_id=eu, minimum=2), policy)
            await send_action(desk, "set_policy", make_change(folder_id=uk, blocking=False), policy)
            file = (await send_action(desk, "status", headers=author))["files"][0]
            move = make_change(folder_id=uk, stamp=file["stamp"])
            await reject_action(desk, "move_file", move, "permission_denied", author)
            await send_action(desk, "move_file", move, desk.bob)
            assert not (await send_action(desk, "review", ref, policy))["blockers"]
            nest = make_change(**london, parent_id=eu, name="London")
            await reject_action(desk, "update_folder", nest, "permission_denied", author)
            await send_action(desk, "update_folder", nest, desk.bob)
            event = desk.store.db.execute(
                "SELECT context FROM audit_events WHERE operation='config_move' AND request_id=?",
                (nest["request_id"],),
            ).fetchone()
            history = json.loads(event[0])
            assert history["before"]["impact"][0]["policy"]["minimum"] == 1
            assert history["after"]["impact"][0]["policy"]["minimum"] == 2
            assert history["after"]["policy"]["blocking"] is False
            rule = await send_action(desk, "folder_policy", dict(folder_id=uk), policy)
            assert rule["minimum_from"] == "Task Group Root / EU" and rule["blocking"] is False
            assert rule["impact"][0]["reviews"] == [ref["pr"]]
            await reject_action(
                desk, "merge_review", make_change(**ref), "merge_blocked", desk.admin
            )
            await send_action(desk, "approve", make_change(**ref), second)
            await send_action(desk, "approve", make_change(**ref), second)
            assert len((await send_action(desk, "review", ref, policy))["approvals"]) == 2
            issue_header(desk.store, "treasury", ["task_group_config_view"])
            await reject_action(
                desk, "merge_review", make_change(**ref), "merge_blocked", desk.admin
            )
            desk.store.db.execute("INSERT INTO accounts(name,enabled) VALUES('rates',0)")
            desk.store.db.commit()
            assert (await send_action(desk, "review", ref, policy))["approvals"] == []
            await send_action(
                desk, "set_policy", make_change(folder_id=uk, stamp=rule["stamp"]), policy
            )
            assert (await send_action(desk, "review", ref, policy))["policy"]["blocking"] is True

    asyncio.run(move_desk())
