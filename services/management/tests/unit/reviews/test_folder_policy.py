"""Apply current policies without erasing earlier review evidence."""

import asyncio
import json

from config_examples import make_change, open_market, send_action
from management_examples import issue_header
from review_examples import grant_reviewer, propose_prices, reject_action


def test_review_london_prices(tmp_path):
    """Preserve votes during renames and apply current inherited rules.

    :param tmp_path: Test-only library.
    :returns: None.
    """

    async def rename_desk():
        """Check two-person control and the distinction between override and inheritance.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            europe = await send_action(desk, "create_folder", make_change(name="EU", parent_id=""))
            eu = europe["folder_id"]
            london = await send_action(desk, "create_folder", make_change(name="UK", parent_id=eu))
            uk = london["folder_id"]
            await send_action(desk, "create_template", make_change(folder_id=uk))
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
            await send_action(desk, "set_policy", make_change(folder_id=uk, blocking=False), policy)
            assert not (await send_action(desk, "review", ref, policy))["blockers"]
            await send_action(desk, "set_policy", make_change(folder_id=eu, minimum=2), policy)
            rename = make_change(**london, name="London")
            await send_action(desk, "rename_folder", rename, author)
            event = desk.store.db.execute(
                "SELECT context FROM audit_events WHERE operation='config_rename_folder' AND request_id=?",
                (rename["request_id"],),
            ).fetchone()
            history = json.loads(event[0])
            assert history["folder_id"] == uk and history["name"] == "London"
            assert history["parent_id"] == eu
            assert len((await send_action(desk, "review", ref, policy))["approvals"]) == 1
            rule = await send_action(desk, "folder_policy", dict(folder_id=uk), policy)
            assert rule["path"] == "Task Group Root / EU / London" and rule["minimum"] == 2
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

    asyncio.run(rename_desk())
