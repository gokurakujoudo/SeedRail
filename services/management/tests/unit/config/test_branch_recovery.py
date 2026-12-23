"""Reject stale sales reports and reconcile interrupted local Git publications."""

import asyncio

import pytest
from config_examples import PRICES, create_market, open_market, run_local
from scenarios.template_scenario import PRICING, ROLLOVER
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_management.config.draft_store import DraftStore
from seedrail_management.config.git_repository import GitRepository
from seedrail_management.identity.access_store import AccessStore


def test_recover_publication(tmp_path):
    """Distinguish committed, definitely unwritten and externally diverged receipts.

    :param tmp_path: Durable private database and market repository.
    :returns: None.
    """
    config = create_market(tmp_path)
    repo = GitRepository(config)
    db = tmp_path / "audit.db"
    with AccessStore(db) as store:
        journal = DraftStore(store)
        for label in ("market", "stock", "forex"):
            key = journal.create_draft(repo.identity, "alice", repo.head, repo.head)
            journal.db.execute(
                "INSERT INTO config_commits VALUES(?,?,?,?,?,?,?,'pending')",
                ("alice", label, "proof", key, repo.identity, "", "new"),
            )
            with pytest.raises(ProtocolError, match="pending"):
                journal.check_revision(journal.read_draft(repo.identity, "alice", key), 0)
        journal.db.commit()
    with AccessStore(db) as store:
        journal = DraftStore(store)
        for label, head, expected in (
            ("market", "new", "committed"),
            ("stock", "", "not_committed"),
            ("forex", "unrelated", "pending"),
        ):
            row = journal.find_receipt("alice", label)
            assert (
                journal.resolve_receipt(row, {"seedrail/" + row["draft"]: head})["status"]
                == expected
            )
            assert journal.find_receipt("alice", label)["status"] == expected
            draft = journal.read_draft(repo.identity, "alice", row["draft"])
            assert draft["revision"] == int(label == "market")
        with pytest.raises(ProtocolError, match="production_changed"):
            journal.create_draft(repo.identity, "alice", "later", "new")


def test_hold_obsolete_branch(tmp_path):
    """An unchanged personal branch must still stop when production advances.

    :param tmp_path: Test configuration home.
    :returns: None.
    """
    settings = create_market(tmp_path)
    root = settings.config_repo

    async def verify_freshness():
        """Change the target after a private save.

        :returns: None.
        """
        async with open_market(tmp_path, settings) as desk:
            state = (await desk.post("status", json={})).json()
            base = dict(repo=state["repo"], base=state["base"], commit=state["base"])
            assert (await desk.post("status", content=b" " * 10485761)).status_code == 413
            assert (await desk.post("browse", json={})).status_code == 409
            assert (await desk.post("receipt", json=base)).status_code == 404
            assert (await desk.post("open", json=base)).status_code == 422
            assert (await desk.post("check", json=base, headers=desk.read)).json()["groups"][
                "pricing"
            ]["enabled"]
            draft = (await desk.post("create", json=base)).json()["draft"]
            args = dict(**base, draft=draft, revision=0)
            assert (await desk.post("save", json=args)).status_code == 422
            assert (await desk.post("preview", json=args)).status_code == 422
            assert (await desk.post("discard", json=args)).json()["revision"] == 1
            args["revision"] = 1
            run_local(root, "branch", "seedrail/" + draft)
            assert (await desk.post("check", json=args)).json()["code"] == "draft_branch_changed"
            repo = GitRepository(settings)
            target = repo.build_commit(
                repo.head, {PRICES: ROLLOVER, "groups/nav.lclcfg": PRICING}, "bob", "extra group"
            )
            run_local(root, "commit", "--allow-empty", "-m", "production update")
            with pytest.raises(ProtocolError, match="update_ref"):
                repo.move_branch("seedrail/new", "0" * 40, target)
            assert "seedrail/new" not in repo.list_branches()
            assert (await desk.post("create", json=base)).json()["code"] == "production_changed"
            assert (await desk.post("commit", json=args)).json()["code"] == "production_changed"

    asyncio.run(verify_freshness())


def test_revoke_during_preview(tmp_path, monkeypatch):
    """A result must not escape when the author lost access during evaluation.

    :param tmp_path: Temporary Git repo.
    :param monkeypatch: Rotate the observed identity before results return.
    :returns: None.
    """
    from seedrail_management.identity.access_store import DeskIdentity
    from seedrail_management.identity.web_sessions import WebSessions

    async def verify_revocation():
        """Simulate a concurrent permission change.

        :returns: None.
        """
        async with open_market(tmp_path, create_market(tmp_path)) as desk:
            checks = iter([DeskIdentity(principal="alice", rights=["config_view"]), None])
            monkeypatch.setattr(WebSessions, "check_request", lambda *args: next(checks))
            assert (await desk.post("status", json={})).json()["code"] == "grants_changed"

    asyncio.run(verify_revocation())
