"""Check a fund closing rule against frozen formal and personal review evidence."""

import asyncio
import json
from pathlib import Path
from unittest.mock import patch

from config_examples import make_change, open_market, send_action
from review_examples import DISABLED_GROUP, FRIDAY_CLOSE, propose_prices
from scenarios.template_scenario import PRICING
from seedrail_management.identity.folder_access import DeskIdentity
from seedrail_management.reviews.release_lookup import read_scenario

FRIDAY = dict(day="2026-12-18", parameters={"portfolio": "UK"})
CHECK = dict(task_instance_id='fund_nav("UK").check_limits', as_of_date=FRIDAY["day"])
FX = dict(task_instance_id='market_close("UK").validate_prices', as_of_date=FRIDAY["day"])
ROUTE = "explain_release"


async def prepare_close(desk):
    """Propose relaxing the check and accepting a skipped check before publication.

    :param desk: Management HTTP client with an isolated library.
    :returns: The main preview and immutable review identity.
    """
    source = (Path(__file__).parents[2] / "scenarios/fund_nav.lclcfg").read_text(encoding="utf8")
    candidate = source.replace("tasks.check_limits.expected_exit_codes: [0]\n", "").replace(
        "tasks.check_limits(required=status.Success)", "tasks.check_limits"
    )
    main = await send_action(desk, "import", make_change("fund_nav", source=source))
    preview = await send_action(desk, "preview", dict(**main, **FRIDAY))
    draft = await send_action(
        desk, "save_as", make_change("fund_nav", branch="skip", source=candidate)
    )
    submission = make_change(
        "fund_nav",
        **draft,
        base=main["version"],
        title="Optional check",
        reason="Review missing positions",
        samples=[FRIDAY],
    )
    return preview, await send_action(desk, "submit_review", submission)


def select_task(side, name):
    """Require a unique named definition in the selected snapshot.

    :param side: Interpreted scenario side.
    :param name: Local task identifier.
    :returns: Its normalized rules.
    """
    (only,) = (task for task in side["tasks"] if task["task_id"] == name)
    return only


def test_release_conditions(tmp_path):
    """Compare rule changes against a real Friday portfolio without running any command.

    :param tmp_path: Isolated desk.
    :returns: None.
    """

    async def check_inputs():
        """Evaluate identical assumptions and check unchanged approval evidence.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            preview, review = await prepare_close(desk)
            await send_action(desk, "approve", make_change("fund_nav", **review), desk.bob)
            saved = await send_action(desk, "review", review)
            assert saved["checks"] == "passed" and saved["approvals"] == ["bob"]
            assert "rule_effects" not in json.dumps(saved)
            attempt = saved["rounds"][0]["checks"][0]["attempt"]
            lookup = dict(review, scenario_id=f"formal:{attempt}:0")
            with patch("seedrail_management.config.preview_runner.invoke_interpreter") as starter:
                table = await send_action(desk, ROUTE, lookup, desk.read)
                starter.assert_not_called()
            assert table["format_version"] == 1 and table["interpreter"] == "0.0.15"
            assert table["before"] == preview["rule_effects"]
            assert table["scenario_id"] == lookup["scenario_id"]
            assert table["task_id"] is None
            assert "argv" not in json.dumps(table)
            first = select_task(table["before"], "check_limits")
            second = select_task(table["after"], "check_limits")
            assert first["allowed"] == ["0"] and second["allowed"] is None
            assert first["examples"]["99"] == "Failure" and second["examples"]["99"] == "Success"
            assert select_task(table["after"], "seeder")["examples"]["3"] == "Skipped"
            before = select_task(table["before"], "publish_nav")["conditions"]
            after = select_task(table["after"], "publish_nav")["conditions"]
            assert [c["path"] for c in before] == [[], [0], [1]]
            assert before[0]["rule"] == "ALL"
            assert before[1]["target"] == CHECK and before[1]["local"]
            assert after[2]["target"] == FX and not after[2]["local"]
            assert before[1]["accepts"] == ["ManuallySucceeded", "Success"]
            assert after[1]["required"] is None and "Skipped" in after[1]["accepts"]
            request = dict(lookup, task_id="publish_nav")
            for fields, left, right, outcome in [
                (dict(exit_code="0"), True, True, "Success"),
                (dict(exit_code="2"), False, True, "Failure"),
                (dict(exit_code="99"), False, True, "Failure"),
                (dict(state="Skipped"), False, True, None),
                (dict(state="ManuallySucceeded"), True, True, None),
                (dict(exception="timeout"), False, False, "Error"),
            ]:
                inputs = [dict(CHECK, **fields), dict(FX, state="Success")]
                result = await send_action(desk, ROUTE, dict(request, inputs=inputs))
                for label, passed in (("before", left), ("after", right)):
                    side = result[label]
                    assert side["verdict"] == ("SATISFIED" if passed else "IMPOSSIBLE")
                    assert side["settled"] and side["reason"] is None
                    leaf = select_task(side, "publish_nav")["conditions"][1]
                    expected = "Success" if passed and outcome == "Failure" else outcome
                    assert leaf["outcome"] == expected
                    assert leaf["effective_state"] == fields.get("state", expected)
            for external, verdict, settled in [
                (None, None, None),
                ("Unsettled", "WAITING", False),
                ("Interrupted", "WAITING", False),
                ("Failure", "IMPOSSIBLE", True),
                ("Success", "SATISFIED", True),
            ]:
                inputs = [dict(CHECK, state="Success")]
                if external:
                    inputs.append(dict(FX, state=external))
                result = await send_action(desk, ROUTE, dict(request, inputs=inputs))
                for label in ("before", "after"):
                    side = result[label]
                    assert (side["verdict"], side["settled"]) == (verdict, settled)
                    assert side["reason"] == (None if external else "missing_input")
                    assert select_task(side, "publish_nav")["conditions"][1]["settled"]
            assert await send_action(desk, "review", review) == saved

    asyncio.run(check_inputs())


def test_reject_untrusted_assumptions(tmp_path):
    """Reject mismatched inputs, forged definitions and lost authorization.

    :param tmp_path: Test-owned proposal and folder assignments.
    :returns: None.
    """

    async def check_rejections():
        """Exercise the public binding and folder checks.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            _, ref = await prepare_close(desk)
            query = dict(ref, scenario_id="formal:1:0", task_id="publish_nav")
            good = dict(CHECK, exit_code="2")
            for change in (
                dict(inputs=[dict(FX, exit_code="0")]),
                dict(inputs=[dict(FX, exception="logs")]),
                dict(inputs=[dict(good, as_of_date="2026-12-17")]),
                dict(inputs=[good, dict(CHECK, state="Failure")]),
                dict(inputs=[CHECK]),
                dict(inputs=[dict(good, state="Success")]),
                dict(inputs=[dict(CHECK, exit_code=2)]),
                dict(inputs=[dict(CHECK, exit_code="1.25")]),
                dict(inputs=[dict(CHECK, state="Ok")]),
                dict(inputs=[good], task_id=None),
                dict(task_id="unknown"),
                dict(depends=None),
                dict(source="malicious"),
                dict(inputs=[dict(good, argv=[])]),
            ):
                reply = await desk.post(ROUTE, json=query | change)
                assert reply.status_code == 422, (change, reply.text)
            for change in (dict(revision=2), dict(scenario_id="formal:1:1"), dict(pr=2)):
                assert (await desk.post(ROUTE, json=query | change)).status_code == 404
            assert (await desk.post(ROUTE, json=query, headers=desk.ops)).status_code == 403
            local = DeskIdentity(
                principal="reader", rights=[], folders={"sibling": ["task_group_config_view"]}
            )

            def revoke_view(db, user, request):
                """Move the grant out of scope after access to the source material.

                :param db: Live library.
                :param user: Authorized reader.
                :param request: Original selection.
                :returns: Saved reports read while the reader held the grant.
                """
                pair = read_scenario(db, user, request)
                desk.service.sessions.replace_grants(local)
                return pair

            path = "seedrail_management.config.config_service.read_scenario"
            with patch(path, side_effect=revoke_view):
                reply = await desk.post(ROUTE, json=query, headers=desk.read)
                assert reply.status_code == 403 and reply.json()["code"] == "grants_changed"
            assert (await desk.post(ROUTE, json=query, headers=desk.read)).status_code == 403

    asyncio.run(check_rejections())


def test_explain_trials(tmp_path):
    """Require original trial ownership until the reviewer chooses to share.

    :param tmp_path: Private configuration and trial journal.
    :returns: None.
    """

    async def share_result():
        """Publish a single result and verify it after reopening the service.

        :returns: None.
        """
        async with open_market(tmp_path) as desk:
            await send_action(desk, "import", make_change(source=PRICING))
            submit, ref = await propose_prices(desk, source=DISABLED_GROUP)
            disabled = await send_action(desk, ROUTE, dict(ref, scenario_id="formal:1:0"))
            assert disabled["after"]["reason"] == "disabled"
            options = make_change(
                **ref, samples=[FRIDAY_CLOSE, dict(day="2026-02-09", parameters={})]
            )
            first, second = (await send_action(desk, "simulate_review", options))["results"]
            private = dict(ref, scenario_id=second["trial"])
            shared = dict(ref, scenario_id=first["trial"], task_id="prices")
            assert (await desk.post(ROUTE, json=shared, headers=desk.read)).status_code == 404
            result = await send_action(desk, ROUTE, shared)
            assert result["before"]["reason"] == "no_dependencies"
            assert not result["after"]["available"] and not result["after"]["tasks"]
            invalid = await send_action(desk, ROUTE, private)
            assert invalid["before"]["reason"] == "invalid_group_preview"
            await send_action(desk, "share_trial", make_change(**ref, trial=first["trial"]))
            assert await send_action(desk, ROUTE, shared, desk.read) == result
            saved = await send_action(
                desk,
                "save",
                make_change(version=submit["version"], stamp=submit["stamp"], source=PRICING),
            )
            current = await send_action(
                desk,
                "submit_review",
                make_change(**ref, **saved, base=submit["base"], samples=[FRIDAY_CLOSE]),
            )
            new = await send_action(desk, ROUTE, dict(current, scenario_id="formal:2:0"))
            assert new["after"]["available"]
            assert await send_action(desk, ROUTE, dict(ref, scenario_id="formal:1:0")) == disabled
            for old in ("formal:1:0", first["trial"], second["trial"]):
                crossed = dict(current, scenario_id=old)
                assert (await desk.post(ROUTE, json=crossed)).status_code == 404
        async with open_market(tmp_path) as reopened:
            assert (await reopened.post(ROUTE, json=private)).status_code == 404
            assert await send_action(reopened, ROUTE, shared, reopened.read) == result

    asyncio.run(share_result())
