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
    assert tuple(bound.group.tasks) == ("prices",)
    assert bound.group.parameters["source"].display_title == "Price feed"
    assert bound.values == {"source": "exchange", "portfolio": "A"}
    first = asyncio.run(preview_seed(request))
    tasks = {task.task_id: task for task in first.tasks}
    assert tasks["prices"].key.task_instance_id == 'pricing("A").prices'
    assert tasks["seeder"].key.task_instance_id == 'pricing("A").seeder'
    assert tasks["prices"].expected_exit_codes is None and tasks["seeder"].expected_exit_codes == (
        0,
    )
    relabelled = make_request(tmp_path, ROLLOVER.replace("Price feed", "行情源"), portfolio="A")
    assert asyncio.run(preview_seed(relabelled)) == first
    custom = make_request(tmp_path, ROLLOVER, portfolio="A", source="backup")
    batch = asyncio.run(preview_seed(custom))
    commands = {task.task_id: task.argv for task in batch.tasks}
    assert commands["prices"][1] == "backup"
    assert commands["seeder"] == ("seedrail-seeder", "advance", "--as-of", "20261221")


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
        (
            'tasks.vendor.argv: ["load"]\ntasks.vendor.business_calendar: calendars.ALL_DAYS',
            "vendor.*business_calendar",
        ),
        (
            "tasks.vendor.priority: 2",
            "vendor.*argv",
        ),
        ('task_group_id: "backup"', "task_group_id"),
        ('tasks.prices.argv: ["other"]', "tasks.prices.argv"),
        ("settlement: calendars.ALL_DAYS\nsettlement: calendars.ALL_WEEKDAYS", "settlement"),
        ("feed.timeout: 30\nfeed.timeout: 45", "feed.timeout"),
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
task_group_template_id: "close"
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
task_group_template_id: "close"
tasks.balance.argv: ["reconcile"]
seeder.business_calendar: calendars.ALL_WEEKDAYS
seeder.argv: seed_next(next_seeder_date)
seeder.not_before: at_time(as_of_date, "18:00+00:00")
"""
    batch = asyncio.run(preview_seed(make_request(tmp_path, text)))
    assert batch.parameters == () and batch.tasks[0].key.task_instance_id == "close().balance"


def test_order_identity_parameters(tmp_path):
    """Use the identity list even if fields were declared in the opposite order.

    :param tmp_path: Private pricing configuration.
    :returns: None.
    :raises AssertionError: The vendor dimension is lost, swapped or not escaped.
    """
    text = ROLLOVER.replace('["portfolio"]', '["source", "portfolio"]')
    request = make_request(tmp_path, text, portfolio="A, B", source='feed"5')
    batch = asyncio.run(preview_seed(request))
    assert batch.task_group_id == r'pricing("feed\"5", "A, B")'
    assert {t.task_id: t.key.task_instance_id for t in batch.tasks} == {
        "prices": r'pricing("feed\"5", "A, B").prices',
        "seeder": r'pricing("feed\"5", "A, B").seeder',
    }


@pytest.mark.parametrize(
    "line",
    [
        'task_group_id_template: "price"',
        'tasks.prices.task_instance_id_template: "old"',
        'task_instance_id_template: "prices"',
    ],
)
def test_refuse_custom_identifiers(tmp_path, line):
    """Require generated identifiers for new templates.

    :param tmp_path: Private configuration directory.
    :param line: A deprecated ID override.
    :returns: None.
    :raises AssertionError: A generated task ID can still be overwritten.
    """
    with pytest.raises(ValueError, match="identity_parameters"):
        asyncio.run(preview_seed(make_request(tmp_path, PRICING + line, portfolio="A")))


@pytest.mark.parametrize("value", ['["missing"]', '["portfolio","portfolio"]', "[42]"])
def test_validate_identity_fields(tmp_path, value):
    """Identify unknown and duplicate identity dimensions before rendering.

    :param tmp_path: Isolated group directory.
    :param value: Invalid identity definition.
    :returns: None.
    :raises AssertionError: The configuration was accepted.
    """
    with pytest.raises(ValueError, match="identity_parameters"):
        asyncio.run(
            preview_seed(
                make_request(tmp_path, PRICING.replace('["portfolio"]', value), portfolio="UK")
            )
        )


@pytest.mark.parametrize("expression", ["42", '"   "', "None", '"pr" + "icing"'])
def test_reject_invalid_group_id(tmp_path, expression):
    """Only accept stable nonblank template identifiers.

    :param tmp_path: Private group directory.
    :param expression: A dynamic or blank identifier.
    :returns: None.
    :raises AssertionError: An invalid group ID is exported.
    """
    text = PRICING.replace('"pricing"', expression)
    with pytest.raises(ValueError, match="task_group_template_id"):
        asyncio.run(preview_seed(make_request(tmp_path, text, portfolio="A")))
