"""Open local test sessions for isolated accounts."""

import httpx

ORIGIN = "http://127.0.0.1:8888"
PASSWORD = "A protected test password"


def open_browser(desk):
    """Use a browser cookie jar without an automation credential.

    :param desk: Running local Management client.
    :returns: Client bound to the approved browser origin.
    """
    return httpx.AsyncClient(
        base_url=ORIGIN + "/v1/",
        headers={"Origin": ORIGIN},
        transport=httpx.ASGITransport(app=desk.service.app),
    )


async def sign_in(browser, name="alice", password=PASSWORD):
    """Open the operator's session and retain the session-bound header.

    :param browser: Isolated browser profile.
    :param name: Stable principal.
    :param password: Private password.
    :returns: Session metadata.
    """
    browser.headers.pop("X-SeedRail-Tab", None)
    browser.headers.pop("X-SeedRail-CSRF", None)
    reply = await browser.post("session/login", json=dict(principal=name, password=password))
    assert reply.status_code == 200, reply.text
    info = reply.json()
    browser.headers["X-SeedRail-Tab"] = info["tab"]
    browser.headers["X-SeedRail-CSRF"] = info["csrf"]
    return info
