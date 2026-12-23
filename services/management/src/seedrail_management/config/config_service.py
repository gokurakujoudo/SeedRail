"""Coordinate authenticated editing without sending requests to the runtime."""

import asyncio
import json
from typing import Any

from fastapi import FastAPI, Request
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.seed_batches import collect_fields

from ..identity.access_store import AccessStore, DeskIdentity
from ..identity.web_sessions import WebSessions
from .config_models import ConfigRequest
from .config_rules import check_content, check_files
from .draft_store import DraftStore, content_key
from .git_repository import GitRepository
from .preview_runner import run_preview


class ConfigService:
    """Mount an independent configuration desk alongside the production monitor."""

    def __init__(self, app: FastAPI, store: AccessStore, sessions: WebSessions):
        """Bind the allowlisted request surface before static asset routing.

        :param app: Local HTTP host.
        :param store: Management database.
        :param sessions: Browser and bearer authentication.
        :returns: None.
        """
        self.journal = DraftStore(store)
        self.sessions = sessions
        self.lock = asyncio.Lock()
        for action in (
            "status",
            "browse",
            "history",
            "create",
            "open",
            "save",
            "discard",
            "check",
            "preview",
            "commit",
            "receipt",
        ):
            app.post("/v1/config/" + action)(self.handle_request)

    async def handle_request(self, request: Request) -> dict[str, Any]:
        """Authenticate before reading input and again before returning private data.

        :param request: Same-origin or bearer request.
        :returns: Sanitized configuration response.
        :raises ProtocolError: Access, Git, secret screening or freshness failed.
        :raises ValueError: Invalid input.
        """
        action = request.url.path.rsplit("/", 1)[-1]
        actor = None
        try:
            user = self.sessions.check_request(request)
            actor = user.principal
            user.require_access(
                "config_view"
                if action in {"status", "browse", "history", "preview", "check"}
                else "config_edit"
            )
            body = await request.body()
            if len(body) > 10 * 1024 * 1024:
                raise ProtocolError("configuration_too_large", 413)
            item = ConfigRequest.model_validate(json.loads(body, object_pairs_hook=collect_fields))
            check_content(item.model_dump_json())
            async with self.lock:
                repo = await asyncio.to_thread(GitRepository, self.sessions.config.git)
                if action != "status" and item.repo != repo.identity:
                    raise ProtocolError("repository_changed")
                result = await self.dispatch_action(request, user, repo, action, item)
                self.verify_user(request, user)
                return result
        except (ValueError, ProtocolError) as error:
            with self.journal.db:
                self.journal.store.write_event(
                    actor,
                    "config_" + action,
                    error.code if isinstance(error, ProtocolError) else "invalid_input",
                )
            raise

    def verify_user(self, request: Request, user: DeskIdentity) -> None:
        """Reject results computed under obsolete grants.

        :param request: Original authenticated request.
        :param user: Grant at the start of computation.
        :returns: None.
        :raises ProtocolError: A grant changed.
        """
        if self.sessions.check_request(request) != user:
            raise ProtocolError("grants_changed", 403)

    async def dispatch_action(
        self,
        request: Request,
        user: DeskIdentity,
        repo: GitRepository,
        action: str,
        item: ConfigRequest,
    ) -> dict[str, Any]:
        """Read immutable snapshots and apply owner-scoped edits.

        :param request: Original identity proof.
        :param user: Current operator.
        :param repo: Validated repository.
        :param action: Registered route.
        :param item: Validated input.
        :returns: Snapshot, receipt or edit acknowledgement.
        :raises ProtocolError: The selected operation is unsafe or stale.
        """
        owner = user.principal
        journal = self.journal
        branches = await asyncio.to_thread(repo.list_branches)
        if action == "status":
            return dict(
                repo=repo.identity,
                base=repo.head,
                branches=branches,
                drafts=journal.list_drafts(repo.identity, owner),
            )
        receipt = journal.find_receipt(owner, item.request_id or "")
        if action in {"commit", "receipt"} and receipt:
            if receipt["repo"] != repo.identity or (
                action == "commit"
                and receipt["fingerprint"] != content_key(item.model_dump(mode="json"))
            ):
                raise ProtocolError("request_changed")
            self.verify_user(request, user)
            return journal.resolve_receipt(receipt, branches)
        if action == "receipt":
            raise ProtocolError("unknown_config_request", 404)
        if not item.draft:
            commit = await asyncio.to_thread(repo.check_commit, item.commit)
            if action == "create":
                if item.base != repo.head:
                    raise ProtocolError("production_changed")
                self.verify_user(request, user)
                with journal.db:
                    key = journal.create_draft(repo.identity, owner, repo.head, commit)
                    journal.store.write_event(
                        owner, "config_create", "created", context=f"{repo.identity}/{key}/{commit}"
                    )
                return dict(draft=key)
            files = await asyncio.to_thread(repo.read_files, commit)
            if action == "browse":
                return dict(files=files)
            if action == "history" and item.path in files:
                return await asyncio.to_thread(repo.read_history, commit, item.path)
            if action not in {"check", "preview"}:
                raise ProtocolError("draft_required", 422)
            return await self.evaluate_files(files, files, item, action)
        user.require_access("config_edit")
        row = journal.read_draft(repo.identity, owner, item.draft)
        original = await asyncio.to_thread(repo.read_files, row["parent"])
        files = check_files(
            {p: v for p, v in (original | json.loads(row["changes"])).items() if v is not None}
        )
        evidence = json.loads(row["evidence"])
        if action == "open":
            return dict(
                original=original,
                files=files,
                evidence=evidence,
                base=row["base"],
                revision=row["revision"],
                parent=row["parent"],
            )
        journal.check_revision(row, item.revision)
        if action in {"save", "discard"}:
            updated = original if action == "discard" else check_files(item.files or {})
            if not updated and action == "save":
                raise ProtocolError("empty_draft", 422)
            self.verify_user(request, user)
            with journal.db:
                journal.save_changes(item.draft, original, updated)
                journal.store.write_event(
                    owner,
                    "config_" + action,
                    "saved",
                    context=f"{repo.identity}/{item.draft}/{item.revision}",
                )
            return dict(revision=item.revision + 1)
        if row["base"] != repo.head or item.base != row["base"]:
            raise ProtocolError("production_changed")
        branch = "seedrail/" + item.draft
        if branches.get(branch, "") != row["tip"]:
            raise ProtocolError("draft_branch_changed")
        base = await asyncio.to_thread(repo.read_files, repo.head)
        data = await self.evaluate_files(files, base, item, action, original)
        self.verify_user(request, user)
        journal.check_revision(row, item.revision)
        if action == "preview":
            if not item.day or "preview" not in data:
                raise ProtocolError("select_enabled_group", 422)
            evidence[item.path] = dict(
                day=item.day.isoformat(), parameters=data["preview"]["parameters"]
            )
            with journal.db:
                journal.db.execute(
                    "UPDATE config_drafts SET evidence=? WHERE id=?",
                    (json.dumps(evidence), item.draft),
                )
                journal.store.write_event(
                    owner, "config_preview", "verified", context=f"{item.draft}/{item.revision}"
                )
        proof = content_key(
            [repo.identity, repo.head, item.draft, item.revision, files, evidence, "0.0.8"]
        )
        missing = [
            name
            for name in data["affected"]
            if data["groups"][name]["enabled"] and data["groups"][name]["path"] not in evidence
        ]
        if action in {"preview", "check"}:
            return dict(**data, missing=missing, proof=proof, evidence=evidence)
        if (
            action != "commit"
            or not item.request_id
            or not item.message.strip()
            or files == original
            or missing
            or proof != item.proof
        ):
            raise ProtocolError("preview_required")
        target = await asyncio.to_thread(
            repo.build_commit, row["parent"], files, owner, item.message
        )
        self.verify_user(request, user)
        with journal.db:
            journal.check_revision(row, item.revision)
            journal.db.execute(
                "INSERT INTO config_commits VALUES(?,?,?,?,?,?,?,'pending')",
                (
                    owner,
                    item.request_id,
                    content_key(item.model_dump(mode="json")),
                    item.draft,
                    repo.identity,
                    row["tip"],
                    target,
                ),
            )
            journal.db.execute(
                "INSERT INTO config_checks VALUES(?,?,?,?)",
                (
                    owner,
                    item.request_id,
                    proof,
                    json.dumps(dict(affected=data["affected"], samples=evidence)),
                ),
            )
            journal.store.write_event(
                owner,
                "config_commit",
                "pending",
                item.request_id,
                context=f"{repo.identity}/{branch}/{repo.head}/{target}",
            )
        record = journal.find_receipt(owner, item.request_id)
        assert record is not None
        await asyncio.to_thread(repo.move_branch, branch, row["tip"] or "0" * len(target), target)
        return journal.finish_commit(record, "committed")

    async def evaluate_files(
        self,
        files: dict[str, str],
        base: dict[str, str],
        item: ConfigRequest,
        action: str,
        parent: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Compute actual group coverage independently of browser claims.

        :param files: Current draft.
        :param base: Production tree.
        :param parent: Last committed tree on the draft branch.
        :param item: Typed input.
        :param action: Requested route.
        :returns: Display data and dependency closure.
        """
        return await asyncio.to_thread(
            run_preview,
            files=files,
            base=base,
            parent=parent,
            selected=item.path if action == "preview" else "",
            day=str(item.day),
            parameters=item.parameters,
        )
