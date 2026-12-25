"""Own the sample dates, saved drafts and review permissions for the pricing desk."""

from config_examples import make_change, send_action
from management_examples import issue_header

FRIDAY_CLOSE = dict(day="2026-02-06", parameters={"portfolio": "UK"})
DISABLED_GROUP = '__LCL_VERSION__: 1\ntask_group_template_id: "pricing"\nenabled: False\n'


async def propose_prices(desk, branch="backup", source=DISABLED_GROUP, samples=None):
    """Propose a single saved change to the feed.

    :param desk: Empty or reopened market client.
    :param branch: Editor's proposed feed name.
    :param source: Exact candidate.
    :param samples: Formal cases.
    :returns: Submitted request and review reference.
    """
    draft = await send_action(desk, "save_as", make_change(branch=branch, source=source))
    base = (await send_action(desk, "status"))["files"][0]["head"]
    body = make_change(
        **draft, title="London prices", reason="Test feed switch", base=base, samples=samples or []
    )
    return body, await send_action(desk, "submit_review", body)


async def reject_action(desk, action, body, code, headers=None):
    """Check the stable rejection reason at the API boundary.

    :param desk: Management client.
    :param action: Route.
    :param body: Attempted action.
    :param code: Expected reason.
    :param headers: Optional alternate actor.
    :returns: None.
    """
    response = await desk.post(action, json=body, headers=headers)
    assert response.status_code >= 400 and response.json()["code"] == code, response.text


def grant_reviewer(desk, name="rates"):
    """Issue only the independent approval right.

    :param desk: Local Management host.
    :param name: Reviewer.
    :returns: Bearer header.
    """
    return issue_header(desk.store, name, ["task_group_config_approval"])
