"""Submit complete, test-owned desk grants through the administrator's browser."""

from config_examples import send_action


async def read_account(browser, name):
    """Read one public account and the directory revision included in its stamp.

    :param browser: Bound administrator or auditor.
    :param name: Account under review.
    :returns: The public account record.
    """
    roster = (await browser.get("accounts")).raise_for_status().json()
    return next(row for row in roster["accounts"] if row["principal"] == name)


async def review_grants(browser, user, folder_id=""):
    """Request a full comparison before the operator chooses whether to apply it.

    :param browser: Bound administrator.
    :param user: All proposed grants for the account.
    :param folder_id: Folder to inspect in detail.
    :returns: Public comparison and the corresponding confirmation request.
    """
    current = await read_account(browser, user["principal"])
    proposal = dict(user=user, revision=current["revision"], folder_id=folder_id)
    preview = await send_action(browser, "accounts/preview", proposal)
    assert preview["complete"] and preview["revision"] == current["revision"]
    return preview, dict(action="grant", confirmation=preview["confirmation"], **proposal)


async def save_grants(browser, user):
    """Replace grants after inspecting all affected paths.

    :param browser: Administrator session.
    :param user: New direct rights.
    :returns: None after checking the result.
    """
    _, body = await review_grants(browser, user)
    assert await send_action(browser, "accounts", body) == {"applied": True}
