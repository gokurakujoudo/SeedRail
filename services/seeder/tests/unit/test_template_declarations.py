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
    assert tasks["prices"].key.task_instance_id == "pricing.A.prices"
    assert tasks["seeder"].key.task_instance_id == "seeder.pricing.A"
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
            'tasks.vendor.task_instance_id_template: f"{task_id}"\ntasks.vendor.argv: ["load"]\ntasks.vendor.business_calendar: calendars.ALL_DAYS',
            "vendor.*business_calendar",
        ),
        (
            'tasks.vendor.task_instance_id_template: f"{task_id}"\ntasks.vendor.priority: 2',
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
task_group_id_template: f"{task_group_template_id}"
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
task_group_id_template: f"{task_group_template_id}"
tasks.balance.task_instance_id_template: f"{task_group_id}.{task_id}"
tasks.balance.argv: ["reconcile"]
seeder.business_calendar: calendars.ALL_WEEKDAYS
seeder.argv: seed_next(next_seeder_date)
seeder.not_before: at_time(as_of_date, "18:00+00:00")
"""
    batch = asyncio.run(preview_seed(make_request(tmp_path, text)))
    assert batch.parameters == () and batch.tasks[0].key.task_instance_id == "close.balance"


def test_select_different_identity_parameters(tmp_path):
    """Allow two tasks to choose different identity dimensions from one parameter set.

    :param tmp_path: Private template workspace.
    :returns: None.
    :raises AssertionError: Either identity comes from an implicit group expression.
    """
    text = ROLLOVER.replace("{task_group_id}.{task_id}", "{task_group_id}.{source}")
    request = make_request(tmp_path, text, portfolio="A", source="vendor")
    batch = asyncio.run(preview_seed(request))
    assert {t.task_id: t.key.task_instance_id for t in batch.tasks} == {
        "prices": "pricing.A.vendor",
        "seeder": "seeder.pricing.A",
    }


@pytest.mark.parametrize("group_fallback", [False, True])
def test_require_every_id_template(tmp_path, group_fallback):
    """Reject a missing ID expression on the second task even with a group fallback.

    :param tmp_path: Private template workspace.
    :param group_fallback: Whether the file still contains a legacy root expression.
    :returns: None.
    :raises AssertionError: A task borrows the group or another task's expression.
    """
    path = "tasks.prices.task_instance_id_template"
    text = "\n".join(line for line in ROLLOVER.splitlines() if not line.startswith(path)) + "\n"
    if group_fallback:
        text += 'task_instance_id_template: f"{task_group_id}.{task_id}"\n'
    request = make_request(tmp_path, text, portfolio="A")
    with pytest.raises(ValueError, match="tasks.*task_instance_id_template"):
        asyncio.run(preview_seed(request))


@pytest.mark.parametrize("expression", ["42", '"   "', "None"])
def test_reject_invalid_group_id(tmp_path, expression):
    """Keep invalid group identities out of the exported pricing batch.

    :param tmp_path: Private group directory.
    :param expression: A non-string or blank lclang result.
    :returns: None.
    :raises AssertionError: An invalid rendered group name is exported.
    """
    text = PRICING.replace('f"{task_group_template_id}.{portfolio}"', expression)
    request = make_request(tmp_path, text, portfolio="A")
    with pytest.raises(ValueError, match="task_group_id_template.*nonblank"):
        asyncio.run(preview_seed(request))


@pytest.mark.parametrize("field", ["task_group_template_id", "task_group_id_template"])
def test_require_group_identity(tmp_path, field):
    """Require both the template name and the expression identifying a group run.

    :param tmp_path: Private group directory.
    :param field: Omitted declaration.
    :returns: None.
    :raises AssertionError: The missing identity is inferred from the filename.
    """
    text = "\n".join(line for line in PRICING.splitlines() if not line.startswith(field + ":"))
    request = make_request(tmp_path, text, portfolio="A")
    with pytest.raises(ValueError, match=field):
        asyncio.run(preview_seed(request))


def test_render_group_once_per_request(tmp_path):
    """Use typed defaults and the portfolio without prefixing independent IDs.

    :param tmp_path: Isolated group file.
    :returns: None.
    :raises AssertionError: Template and group identities collapse or leak into all keys.
    """
    text = ROLLOVER.replace(
        'f"{task_group_template_id}.{portfolio}"',
        'f"{task_group_template_id}.{portfolio}.{source}"',
    )
    text = text.replace(
        'tasks.prices.task_instance_id_template: f"{task_group_id}.{task_id}"',
        'tasks.prices.task_instance_id_template: f"market.{portfolio}"',
    )
    batch = asyncio.run(preview_seed(make_request(tmp_path, text, portfolio="A")))
    assert batch.task_group_template_id == "pricing"
    assert batch.task_group_id == "pricing.A.exchange"
    assert {spec.key.task_instance_id for spec in batch.tasks} == {
        "market.A",
        "seeder.pricing.A.exchange",
    }
