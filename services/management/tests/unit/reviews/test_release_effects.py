"""Exercise frozen, incomplete and redacted rule material without a live journal."""

import json
from unittest.mock import patch

import pytest
from seedrail_management.reviews.release_effects import (
    ReleaseQuery,
    describe_report,
    explain_pair,
    history_effects,
)

DAY = "2026-12-18"
TARGET = dict(task_instance_id="portfolio.check", as_of_date=DAY)
OTHER = dict(task_instance_id="portfolio.other", as_of_date=DAY)
KEY = dict(task_instance_id="portfolio.publish", as_of_date=DAY)
CHECK = dict(
    task_id="check",
    key=TARGET,
    initial_state="Paused",
    skip_when=True,
    expected_exit_codes=[2, 2],
    depends=None,
)
LEAF = dict(target=TARGET, required="Success")
PUBLISH = dict(CHECK, key=KEY, task_id="publish", expected_exit_codes=None, depends=LEAF)


def test_changed_business_day():
    """Require the selected instance when a task name denotes two different days.

    :returns: None.
    :raises AssertionError: An assumption applied to a different day's downstream task.
    """
    monday = dict(KEY, as_of_date="2026-12-21")
    query = dict(pr=1, revision=1, scenario_id="trial", task_id="publish")
    paired = dict(
        before=dict(preview=dict(tasks=[PUBLISH])),
        after=dict(preview=dict(tasks=[dict(PUBLISH, key=monday)])),
    )
    with pytest.raises(ValueError, match="downstream"):
        explain_pair(ReleaseQuery.model_validate(query), paired)
    for day, selected, other in ((KEY, "before", "after"), (monday, "after", "before")):
        request = dict(query, downstream=day, inputs=[dict(TARGET, state="Success")])
        result = explain_pair(ReleaseQuery.model_validate(request), paired)
        assert result["downstream"] == day
        assert result[selected]["verdict"] == "SATISFIED"
        assert result[other]["reason"] == "missing_task" and result[other]["verdict"] is None
        assert result[other]["tasks"][0]["conditions"][0]["effective_state"] is None
    for change in (dict(downstream=OTHER), dict(downstream=KEY, task_id=None)):
        with pytest.raises(ValueError, match="downstream"):
            explain_pair(ReleaseQuery.model_validate(query | change), paired)


def test_older_definitions():
    """Distinguish an unknown source from an unrestricted exit policy.

    :returns: None.
    """
    partial = dict(PUBLISH, depends=dict(rule="ANY", children=[dict(target=TARGET)]))
    for report, reason in (
        (dict(enabled=True), "identifier_only"),
        (dict(skipped=True, error="upstream_unavailable"), "skipped"),
        (dict(error="preview_timeout"), "preview_timeout"),
        (dict(enabled=False), "disabled"),
        (dict(preview=dict(tasks=[{}])), "incomplete_snapshot"),
        (dict(preview=dict(tasks=[partial])), "incomplete_snapshot"),
        (dict(preview=dict(tasks=[CHECK, CHECK])), "incomplete_snapshot"),
        (dict(preview=dict(tasks=[CHECK, dict(PUBLISH, task_id="check")])), "incomplete_snapshot"),
        (dict(preview=dict(tasks=[dict(CHECK, task_id="seeder")])), "incomplete_snapshot"),
    ):
        outcome = describe_report(report)
        assert not outcome["available"] and outcome["reason"] == reason
        assert not outcome["tasks"] and outcome["verdict"] is outcome["settled"] is None
    valid = describe_report(dict(preview=dict(tasks=[CHECK, PUBLISH])))
    assert valid["available"] and valid["reason"] is None
    check, publish = valid["tasks"]
    assert check["allowed"] == ["2"] and check["examples"]["0"] == "Failure"
    assert check["skip_when"] and check["initial_state"] == "Paused"
    assert publish["examples"]["3"] == "Success"
    assert publish["conditions"][0]["accepts"] == ["Success"]
    with patch("seedrail_management.reviews.release_effects.MAX_EFFECT_BYTES", 1):
        limited = describe_report(dict(preview=dict(tasks=[CHECK, PUBLISH])))
    assert limited["reason"] == "too_large" and not limited["tasks"]
    query = ReleaseQuery.model_validate(dict(pr=1, revision=1, scenario_id="formal:1:0"))
    pair = explain_pair(query, dict(after=dict(preview=dict(tasks=[CHECK, PUBLISH]))))
    assert pair["before"]["reason"] == "incomplete_snapshot" and pair["after"] == valid


def test_precise_exits():
    """Compare large signed codes without JavaScript number rounding.

    :returns: None.
    """
    exact = 2**64 + 1
    check = dict(CHECK, expected_exit_codes=[exact, -1, exact], skip_when=False)
    paired = dict(
        before=dict(preview=dict(tasks=[check, PUBLISH])),
        after=dict(preview=dict(tasks=[dict(check, expected_exit_codes=[]), PUBLISH])),
    )
    query = dict(pr=1, revision=1, scenario_id="trial", task_id="publish")
    for fields, verdict in (
        (dict(exit_code=str(exact)), "SATISFIED"),
        (dict(exit_code="-1"), "SATISFIED"),
        (dict(exit_code=str(exact - 1)), "IMPOSSIBLE"),
        (dict(state="Skipped"), "IMPOSSIBLE"),
        (dict(state="ManuallySucceeded"), "IMPOSSIBLE"),
    ):
        request = ReleaseQuery.model_validate(dict(query, inputs=[dict(TARGET, **fields)]))
        comparison = explain_pair(request, paired)
        assert comparison["before"]["tasks"][0]["allowed"] == ["-1", str(exact)]
        assert comparison["before"]["verdict"] == verdict
        assert comparison["after"]["tasks"][0]["allowed"] is None
        assert comparison["after"]["verdict"] == ("SATISFIED" if "exit_code" in fields else verdict)


def test_restricted_history():
    """Preserve the original response and never infer a count for a hidden condition.

    :returns: None.
    """
    row = dict(
        day=DAY,
        task=KEY["task_instance_id"],
        before=dict(PUBLISH, restricted=True),
        after=None,
        confirmation="original",
    )
    original = json.dumps(row)
    rules = history_effects(row)
    assert json.dumps(row) == original
    assert rules["after"]["reason"] == "missing_task"
    assert "portfolio.check" not in json.dumps(rules)
    assert rules["before"]["tasks"][0]["restricted"]
    assert not rules["before"]["tasks"][0]["conditions"]


def test_count_leaf_paths():
    """Keep both occurrences of one key and wait for the nested unsettled leaf.

    :returns: None.
    """
    any_feed = dict(
        rule="ANY", n=None, children=[LEAF, dict(target=OTHER, required=["Success", "Failure"])]
    )
    depends = dict(rule="EXACTLY_N", n=2, children=[any_feed, LEAF])
    submission = dict(preview=dict(tasks=[CHECK, dict(PUBLISH, depends=depends)]))
    query = dict(
        pr=1,
        revision=1,
        scenario_id="formal:1:0",
        task_id="publish",
        inputs=[dict(TARGET, exit_code="2"), dict(OTHER, state="WaitTime")],
    )
    result = explain_pair(
        ReleaseQuery.model_validate(query), dict(before=submission, after=submission)
    )
    for side in ("before", "after"):
        assert not result[side]["settled"] and result[side]["verdict"] == "WAITING"
        root, inner, first, other, repeat = result[side]["tasks"][1]["conditions"]
        assert root["n"] == 2 and inner["verdict"] == "SATISFIED" and not inner["settled"]
        assert first["path"] == [0, 0] and repeat["path"] == [1]
        assert first["effective_state"] == repeat["effective_state"] == "Success"
        assert other["effective_state"] == "WaitTime"
    query["inputs"][1]["state"] = "Failure"
    completed = explain_pair(
        ReleaseQuery.model_validate(query), dict(before=submission, after=submission)
    )
    assert completed["after"]["verdict"] == "SATISFIED" and completed["after"]["settled"]
    query["inputs"] = [dict(TARGET, state="Success")]
    missing = explain_pair(
        ReleaseQuery.model_validate(query), dict(before=submission, after=submission)
    )
    assert missing["before"]["verdict"] is None and missing["after"]["settled"] is None


def test_changed_identity():
    """Do not reuse Friday's code for another key, date or hidden rule.

    :returns: None.
    """
    before = dict(preview=dict(tasks=[CHECK, PUBLISH]))
    monday = dict(TARGET, as_of_date="2026-12-21")
    later = dict(PUBLISH, depends=dict(target=monday, required=None))
    query = ReleaseQuery.model_validate(
        dict(
            pr=1,
            revision=1,
            scenario_id="trial",
            task_id="publish",
            inputs=[dict(TARGET, exit_code="2")],
        )
    )
    after = dict(preview=dict(tasks=[CHECK, later]))
    result = explain_pair(query, dict(before=before, after=after))
    assert result["before"]["verdict"] == "SATISFIED"
    assert result["after"]["reason"] == "missing_input" and result["after"]["settled"] is None
    hidden = dict(preview=dict(tasks=[dict(PUBLISH, restricted=True)]))
    assert explain_pair(query, dict(before=before, after=hidden))["after"]["reason"] == "restricted"
    removed = dict(preview=dict(tasks=[CHECK]))
    assert (
        explain_pair(query, dict(before=before, after=removed))["after"]["reason"] == "missing_task"
    )
    with pytest.raises(ValueError, match="external"):
        explain_pair(query, dict(before=before, after=dict(preview=dict(tasks=[PUBLISH]))))
