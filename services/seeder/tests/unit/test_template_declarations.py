"""Check the single-group file layout and independently declared parameters."""

import asyncio

import pytest
from scenarios.template_scenario import PRICING, ROLLOVER, make_request
from seedrail_seeder.task_templates import preview_seed
from seedrail_seeder.template_inputs import bind_template


def test_discover_market_tasks(tmp_path):
    """Discover two task sections without a list and resolve only each task's fields.

    :param tmp_path: Isolated group folder.
    :returns: None.
    :raises AssertionError: Task fields leak, a default is missed or a label changes identity.
    """
    request = make_request(tmp_path, ROLLOVER, portfolio="A")
    bound = asyncio.run(bind_template(request))
    assert tuple(bound.group.tasks) == ("prices", "roll")
    assert bound.group.parameters["source"].display_title == "Price feed"
    assert bound.values == {"source": "exchange", "portfolio": "A"}
    first = asyncio.run(preview_seed(request))
    assert first.tasks[0].key.task_instance_id == "pricing.prices.A"
    assert first.tasks[0].expected_exit_codes is None and first.tasks[1].expected_exit_codes == (0,)
    relabelled = make_request(tmp_path, ROLLOVER.replace("Price feed", "行情源"), portfolio="A")
    assert asyncio.run(preview_seed(relabelled)) == first
    custom = make_request(tmp_path, ROLLOVER, portfolio="A", source="backup")
    batch = asyncio.run(preview_seed(custom))
    assert batch.tasks[0].argv[1] == "backup" and 'source="backup"' in batch.tasks[1].argv


def test_keep_falsy_local_defaults(tmp_path):
    """Keep empty strings, zero and false while defaulting an omitted title to its key.

    :param tmp_path: Isolated group folder.
    :returns: None.
    :raises AssertionError: Missing and falsy values are treated alike.
    """
    text = (
        PRICING
        + """parameters.limit.type: "int"
parameters.limit.default: 0
parameters.publish.type: "bool"
parameters.publish.default: False
parameters.suffix.type: "str"
parameters.suffix.default: ""
tasks.prices.priority: limit
"""
    )
    request = make_request(tmp_path, text, portfolio="A")
    bound = asyncio.run(bind_template(request))
    assert bound.group.parameters["publish"].display_title == "publish"
    assert bound.values["publish"] is False and bound.values["suffix"] == ""
    assert asyncio.run(preview_seed(request)).tasks[0].priority == 0
    assert bound.values["limit"] == 0 and type(bound.values["limit"]) is int


@pytest.mark.parametrize(
    "extra,reason",
    [
        ('parameters.default.type: "str"', r"parameters\.default\.type"),
        ('parameters.default.default: "exchange"', r"parameters\.default\.default"),
        ('parameters.default.display_title: "Shared"', r"parameters\.default"),
        ('parameters.vendor.display_title: "Vendor"', "vendor.*type"),
        ('parameters.vendor.type: "number"', "vendor.*type"),
        ('parameters.vendor.display_name: "Feed"', "vendor.*display_name"),
        ('parameters.site: "SH"', "parameters.site"),
        ('parameters.site.type.title: "SH"', "parameters.site.type.title"),
        ('parameters.site.type: "str"\nparameters.site.display_title: "  "', "site.*display_title"),
        ("prices.expected_exit_codes: [0]", "tasks.prices.expected_exit_codes"),
        ('tasks.vendor: "load"', "tasks.vendor"),
        ('tasks.vendor.argv: ["load"]', "tasks.vendor.business_calendar"),
        ('tasks.vendor.business_calendar: "weekdays"', "vendor.*argv"),
        ('task_group_id: "backup"', "task_group_id"),
        ('tasks.prices.argv: ["other"]', "tasks.prices.argv"),
    ],
)
def test_reject_ambiguous_declarations(tmp_path, extra, reason):
    """Reject shared defaults, incomplete declarations and duplicate group identities.

    :param tmp_path: Isolated group folder.
    :param extra: Invalid declaration in the market template.
    :param reason: Operator context identifying the declaration.
    :returns: None.
    :raises AssertionError: Invalid input becomes a published task.
    """
    request = make_request(tmp_path, PRICING + extra + "\n", portfolio="A")
    with pytest.raises(ValueError, match="(?s)" + reason):
        asyncio.run(preview_seed(request))


@pytest.mark.parametrize("legacy", ['tasks: ["prices"]', 'parameters: {"desk":{"type":"str"}}'])
def test_reject_old_collections(tmp_path, legacy):
    """Flag obsolete arrays or maps instead of silently losing a trading task.

    :param tmp_path: Isolated group folder.
    :param legacy: Root collection from a previous development build.
    :returns: None.
    :raises AssertionError: An old collection is silently ignored.
    """
    text = (
        """__LCL_VERSION__: 1
task_group_id: "close"
task_instance_id_template: f"{task_id}"
"""
        + legacy
        + "\n"
    )
    request = make_request(tmp_path, text)
    with pytest.raises(ValueError, match=legacy.split(":")[0]):
        asyncio.run(preview_seed(request))


def test_seed_without_parameters(tmp_path):
    """Allow a fixed reconciliation command with no group parameters.

    :param tmp_path: Isolated group folder.
    :returns: None.
    :raises AssertionError: A fixed task needs a synthetic parameter or explicit task list.
    """
    text = """__LCL_VERSION__: 1
task_group_id: "close"
task_instance_id_template: f"{task_group_id}.{task_id}"
tasks.balance.argv: ["reconcile"]
tasks.balance.business_calendar: "weekdays"
"""
    batch = asyncio.run(preview_seed(make_request(tmp_path, text)))
    assert batch.parameters == () and batch.tasks[0].key.task_instance_id == "close.balance"
