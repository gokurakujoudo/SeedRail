"""Exercise Git, genuine evaluation and authorization together in the unit workspace."""

import asyncio

from config_examples import PRICES, create_market, open_market, run_local
from scenarios.template_scenario import ROLLOVER


def test_commit_prices(tmp_path):
    """Protect the local analyst's index through a complete simulation and branch write.

    :param tmp_path: Temporary market root.
    :returns: None.
    """
    config = create_market(tmp_path)
    root = config.config_repo
    (root / PRICES).write_bytes(b"local staged prices")
    run_local(root, "add", PRICES)
    (root / PRICES).write_bytes(b"outstanding edit")
    (root / "notes").write_bytes(b"untracked")
    index = (root / ".git/index").read_bytes()

    async def submit_change():
        """Preview a new feed and confirm the exact revision.

        :returns: None.
        """
        async with open_market(tmp_path, config) as desk:
            response = await desk.post("status", json={})
            state = response.raise_for_status().json()
            origin = dict(repo=state["repo"], base=state["base"])
            current = dict(**origin, commit=state["base"])
            assert (await desk.post("status", json={}, headers=desk.ops)).status_code == 403
            assert (await desk.post("create", json=current, headers=desk.read)).status_code == 403
            assert (await desk.post("browse", json=current, headers=desk.read)).json()["files"][
                PRICES
            ] == ROLLOVER
            history = (await desk.post("history", json=dict(**current, path=PRICES))).json()
            assert history["blame"][0] == "Analyst" and "Friday market" in history["history"][0]
            draft = (await desk.post("create", json=current)).json()["draft"]
            args = dict(**origin, draft=draft, revision=0)
            assert (await desk.post("open", json=args, headers=desk.bob)).status_code == 404
            assert (await desk.post("open", json=args)).json()["files"][PRICES] == ROLLOVER
            data = {PRICES: ROLLOVER.replace("exchange", "backup")}
            assert (await desk.post("save", json=dict(**args, files=data))).json() == {
                "revision": 1
            }
            assert (await desk.post("discard", json=args)).json()["code"] == "draft_changed"
            args["revision"] = 1
            command = dict(**args, request_id="switch-feed", message="Use backup market")
            check = (await desk.post("check", json=args)).raise_for_status().json()
            assert check["missing"] == ["pricing"]
            assert (await desk.post("commit", json=command)).json()["code"] == "preview_required"
            preview = (
                (
                    await desk.post(
                        "preview",
                        json=dict(
                            **args, path=PRICES, day="2026-02-09", parameters={"portfolio": "A"}
                        ),
                    )
                )
                .raise_for_status()
                .json()
            )
            assert preview["missing"] == [] and "backup" in str(preview["preview"])
            command["proof"] = preview["proof"]
            result = (await desk.post("commit", json=command)).raise_for_status().json()
            assert result["status"] == "committed"
            assert (await desk.post("commit", json=command)).json() == result
            assert (
                await desk.post("commit", json=command | {"message": "changed"})
            ).status_code == 409
            assert (await desk.post("receipt", json=command)).json() == result
            assert run_local(root, "show", result["target"] + ":" + PRICES) == data[PRICES].encode()
            assert run_local(root, "show", result["target"] + ":README") == b"retained"
            assert run_local(root, "rev-parse", "main").decode().strip() == state["base"]
            fork = (
                await desk.post(
                    "create", json=current | {"commit": result["target"]}, headers=desk.bob
                )
            ).json()
            assert fork["draft"] != draft
            working = dict(**origin, draft=fork["draft"], revision=0)
            assert (await desk.post("open", json=working, headers=desk.bob)).json()[
                "parent"
            ] == result["target"]
            await desk.post(
                "save", json=dict(**working, files={PRICES: ROLLOVER}), headers=desk.bob
            )
            working["revision"] = 1
            reverted = (
                (await desk.post("check", json=working, headers=desk.bob)).raise_for_status().json()
            )
            assert reverted["missing"] == ["pricing"]
            assert (await desk.post("status", json={})).json()["drafts"][0]["tip"] == result[
                "target"
            ]

    asyncio.run(submit_change())
    assert (root / ".git/index").read_bytes() == index
    assert (root / PRICES).read_bytes() == b"outstanding edit" and (
        root / "notes"
    ).read_bytes() == b"untracked"
