"""Exercise installed templates, approved changes, weekend continuation and log lookup."""

import base64
import json
import subprocess
import time

from config_examples import make_change
from scenarios.template_scenario import PRICING

FRIDAY = "2026-02-06"
MONDAY = "2026-02-09"
PARAMETERS = {"portfolio": "UK"}


def prepare_template(tools, group):
    """Prepare one local, read-only desk command and one bounded weekend continuation.

    :param tools: Fresh environment containing the executable.
    :param group: Market, position or reporting template.
    :returns: Complete template with an explicit exit policy.
    """
    program = (tools / "python.exe").as_posix()
    command = 'import sys; print("published", *sys.argv[1:]); print("checked", file=sys.stderr)'
    args = json.dumps([program, "-IB", "-c", command, group])[:-1]
    line = f'tasks.close.argv: {args}, portfolio, f"{{as_of_date}}"]'
    text = (
        PRICING.replace('"pricing"', f'"{group}"')
        .replace('tasks.prices.argv: ["import", source, portfolio, f"{as_of_date}"]', line)
        .replace(
            'seeder.initial_state: "Paused"',
            'seeder.initial_state: "Initialized" if as_of_date == parse_ymd("20260206") else "Paused"',
        )
    )
    text += "tasks.close.expected_exit_codes: [0]\n"
    if group == "positions":
        text = text.replace("calendars.ALL_WEEKDAYS", "calendars.ALL_DAYS")
    if group == "reports":
        text += (
            "tasks.close.depends: groups.pricing(portfolio).close & "
            "groups.positions(portfolio).close(as_of_date=calendars.ALL_WEEKDAYS.prev_bd(as_of_date))\n"
        )
    return text


def submit_request(desk, path, body, headers=None):
    """Send one intentional operation and require a usable receipt.

    :param desk: Operator's installed Management client.
    :param path: Public operation.
    :param body: Request with unique operation ID.
    :param headers: Optional independent reviewer.
    :returns: JSON acknowledgement.
    :raises AssertionError: The host refused this business operation.
    """
    response = desk.post(path, json=body, headers=headers)
    assert response.is_success, (path, response.status_code, response.text[:240])
    return response.json()


def exercise_market(desk, tools, approver):
    """Run the approved quote feed, Friday positions and Monday report through real services.

    :param desk: Operator with edit and execution rights.
    :param tools: Installed application scripts.
    :param approver: Independent configuration reviewer.
    :returns: Monday report execution and the folder visible to the reporting desk.
    :raises AssertionError: A deployment, rollover, release or historical read failed.
    :raises OSError: The offline template could not be written or opened.
    :raises subprocess.CalledProcessError: Offline evaluation failed.
    """
    directory = submit_request(
        desk, "config/create_folder", make_change("", name="Reporting", parent_id="")
    )
    for group in ("pricing", "positions", "reports"):
        text = prepare_template(tools, group)
        folder = directory["folder_id"] if group == "reports" else ""
        first = submit_request(
            desk, "config/import", make_change(group, source=text, folder_id=folder)
        )["version"]
        if group == "pricing":
            template = tools.parent.parent / "pricing.lclcfg"
            template.write_text(text, encoding="utf8")
            output = template.with_suffix(".json")
            subprocess.run(
                [
                    tools / "seedrail-seeder.exe",
                    "seed",
                    "--as-of",
                    "20260206",
                    "-o",
                    "template",
                    template,
                    "-o",
                    "parameters.portfolio",
                    "UK",
                    "-o",
                    "output",
                    output,
                ],
                check=True,
                cwd=template.parent,
                timeout=80,
            )
            assert len(json.loads(output.read_bytes())["tasks"]) == 2
            draft = submit_request(
                desk,
                "config/save_as",
                make_change(
                    group, branch="afternoon", source=text + "tasks.close.priority: 3100\n"
                ),
            )
            review = submit_request(
                desk,
                "config/submit_review",
                make_change(
                    group,
                    **draft,
                    base=first,
                    title="Market close priority",
                    activate=True,
                    reason="Publish prices before intraday reports",
                    samples=[dict(day=FRIDAY, parameters=PARAMETERS)],
                ),
            )
            submit_request(desk, "config/approve", make_change(group, **review), approver)
            merged = submit_request(desk, "config/merge_review", make_change(group, **review))
            assert merged["official"] == 2
            version = merged["version"]
            previous = first
            pricing_head = version
        else:
            submit_request(
                desk,
                "config/publish",
                make_change(group, head=first, active=True, sequence=0),
                approver,
            )
            version = first
        submit_request(
            desk,
            "seeders/run",
            make_change(
                group,
                version=version,
                day=FRIDAY,
                parameters=PARAMETERS,
                task_names=["seeder"] if group == "reports" else None,
            ),
        )
    end = time.monotonic() + 180
    while time.monotonic() < end:
        response = desk.get(
            "instances/detail",
            params={
                "task_instance_id": 'reports("UK").close',
                "as_of_date": MONDAY,
            },
        )
        if response.is_success and response.json()["state"] == "Success":
            submit_request(
                desk,
                "config/publish",
                make_change(
                    "pricing", head=pricing_head, version=previous, active=True, sequence=1
                ),
                approver,
            )
            return response.json()["latest_id"], directory["folder_id"]
        time.sleep(0.5)
    states = desk.get("instances").json()
    raise AssertionError([(r["key"], r["state"]) for r in states["items"]])


def verify_report(desk, eid, source):
    """Check both stream contents and the actual Friday-to-Monday evidence.

    :param desk: Authenticated installed monitor.
    :param eid: Stable Monday report attempt.
    :param source: Runtime identity surviving restart.
    :returns: None.
    :raises AssertionError: A log or upstream version was lost.
    """
    trace = (
        desk.get(f"executions/{eid}/dispatch", params={"source": source}).raise_for_status().json()
    )
    assert trace["frame"] and trace["total"] == 3
    assert [row["key"]["as_of_date"] for row in trace["conditions"][1:]] == [MONDAY, FRIDAY]
    assert all(row["used"] for row in trace["conditions"])
    templates = {
        row["template"]: row for row in desk.get("seeders").raise_for_status().json()["templates"]
    }
    assert templates["pricing"]["published"] == 1 and templates["pricing"]["official"] == 2
    positions = dict(task_instance_id='positions("UK").close', as_of_date="2026-02-07")
    assert desk.get("instances/detail", params=positions).is_success
    missing = dict(task_instance_id='reports("UK").close', as_of_date=FRIDAY)
    assert desk.get("instances/detail", params=missing).status_code == 404
    for stream, fragment in (
        ("stdout", b"published reports UK 2026-02-09"),
        ("stderr", b"checked"),
    ):
        row = (
            desk.get(f"executions/{eid}/logs", params={"stream": stream}).raise_for_status().json()
        )
        assert row["complete"] and fragment in base64.b64decode(row["data"])
