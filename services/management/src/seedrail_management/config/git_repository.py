"""Read local Git objects and build commits without touching the operator's index."""

import hashlib
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from seedrail_contracts.rpc_transport import ProtocolError

from ..identity.access_store import GitSettings
from .config_rules import CONTENT_LIMIT, check_content, check_files, check_path


class GitRepository:
    """Bind operations to a configured repository and an explicit local binary."""

    def __init__(self, settings: GitSettings | None):
        """Reject implicit discovery, missing repositories and platform sources.

        :param settings: Private host settings.
        :returns: None.
        :raises ProtocolError: Local configuration is unavailable or unsafe.
        """
        if settings is None:
            raise ProtocolError("config_not_configured", 503)
        self.exe = settings.executable
        if not self.exe.is_absolute() or not self.exe.is_file():
            raise ProtocolError("git_executable_unavailable", 503)
        self.root = settings.config_repo.resolve()
        if not settings.config_repo.is_absolute() or not (self.root / ".git").is_dir():
            raise ProtocolError("config_repository_unavailable", 503)
        meta = self.root / ".git"
        if (
            meta.resolve() != meta
            or (self.root / "services/management/src/seedrail_management").exists()
        ):
            raise ProtocolError("unsafe_config_repository", 422)
        stat = meta.stat()
        self.identity = hashlib.sha256(f"{meta}:{stat.st_dev}:{stat.st_ino}".encode()).hexdigest()
        self.head = (
            self.run_git("rev-parse", "--verify", "refs/heads/main^{commit}").decode().strip()
        )
        if b"services/management/src/seedrail_management/" in self.run_git(
            "ls-tree", "-r", "--name-only", self.head, "--", "services/management"
        ):
            raise ProtocolError("unsafe_config_repository", 422)

    def run_git(
        self, *args: str, data: bytes = b"", index: Path | None = None, author: str = "SeedRail"
    ) -> bytes:
        """Run bounded local plumbing without user filters, hooks or network transports.

        :param args: Trusted options and validated literal operands.
        :param data: Standard input.
        :param index: Disposable staging index.
        :param author: Verified principal.
        :returns: Raw output.
        :raises ProtocolError: Git failed, timed out or returned excessive output.
        """
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper() in {"PATH", "SYSTEMROOT", "TEMP", "TMP", "WINDIR"}
        }
        env.update(
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_TERMINAL_PROMPT="0",
            GIT_ALLOW_PROTOCOL="",
            GIT_NO_LAZY_FETCH="1",
            GIT_NO_REPLACE_OBJECTS="1",
            GIT_AUTHOR_NAME=author,
            GIT_COMMITTER_NAME=author,
            GIT_AUTHOR_EMAIL=author + "@seedrail.invalid",
            GIT_COMMITTER_EMAIL=author + "@seedrail.invalid",
            GIT_LITERAL_PATHSPECS="1",
        )
        if index:
            env["GIT_INDEX_FILE"] = str(index)
        try:
            output = subprocess.run(
                [
                    str(self.exe),
                    "-c",
                    "core.hooksPath=" + os.devnull,
                    "-c",
                    "core.fsmonitor=false",
                    "-c",
                    "commit.gpgSign=false",
                    *args,
                ],
                env=env,
                cwd=self.root,
                input=data,
                stderr=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                timeout=12,
                check=True,
            ).stdout
        except (OSError, subprocess.SubprocessError) as exc:
            raise ProtocolError("git_" + args[0].replace("-", "_") + "_failed", 409) from exc
        if len(output) > 8 * 1024 * 1024:
            raise ProtocolError("configuration_too_large", 413)
        return output

    def list_branches(self) -> dict[str, str]:
        """List exact branch heads, never accepting client revision expressions.

        :returns: Local branches and object IDs.
        """
        lines = check_content(
            self.run_git(
                "for-each-ref",
                "--format=%(refname:strip=2) %(objectname)",
                "refs/heads/main",
                "refs/heads/seedrail/",
            ).decode()
        )
        return dict(line.split(" ", 1) for line in lines.splitlines())

    def check_commit(self, commit: str) -> str:
        """Authorize only published local branch history.

        :param commit: Full object identifier.
        :returns: Verified identifier.
        :raises ProtocolError: Invalid or unreachable commit.
        """
        if not re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", commit) or not self.run_git(
            "for-each-ref",
            "--contains=" + commit,
            "--count=1",
            "refs/heads/main",
            "refs/heads/seedrail/",
        ):
            raise ProtocolError("unknown_config_commit", 404)
        return commit

    def read_files(self, commit: str) -> dict[str, str]:
        """Read managed sources directly from blobs, preserving CRLF and BOM.

        :param commit: Verified revision.
        :returns: UTF-8 files keyed by repository path.
        :raises ProtocolError: The tree contains an unsafe entry or oversized document.
        """
        tree = self.run_git("ls-tree", "-rlz", commit, "--", "groups", "common")
        files: dict[str, str] = {}
        for row in tree.split(b"\0")[:-1]:
            metadata, name = row.decode().split("\t", 1)
            mode, _, oid, size = metadata.split()
            if mode != "100644" or int(size) > CONTENT_LIMIT or len(files) >= 256:
                raise ProtocolError("unsupported_config_text", 422)
            files[check_path(name)] = self.run_git("cat-file", "blob", oid).decode()
        return check_files(files)

    def read_history(self, commit: str, path: str) -> dict[str, object]:
        """Show committed file changes and content-free line ownership.

        :param commit: Selected reachable revision.
        :param path: Literal file name.
        :returns: Commit metadata and per-line attribution.
        """
        self.read_files(commit)[check_path(path)]
        history = self.run_git(
            "log", "-100", "--format=%H%x09%an%x09%as%x09%s", "--follow", commit, "--", path
        )
        blame = self.run_git("blame", "--line-porcelain", commit, "--", path)
        return dict(
            history=check_content(history.decode()).splitlines(),
            blame=[
                line[7:]
                for line in check_content(blame.decode()).splitlines()
                if line.startswith("author ")
            ],
            commits=re.findall(r"(?m)^([a-f0-9]{40,64}) \d+ \d+", blame.decode()),
        )

    def build_commit(self, base: str, files: dict[str, str], author: str, message: str) -> str:
        """Write unreachable objects via a private index before journaling publication.

        :param base: Frozen parent.
        :param files: Complete managed tree.
        :param author: Authenticated user.
        :param message: Checked commit subject.
        :returns: Candidate object ID.
        """
        previous = self.read_files(base)
        with TemporaryDirectory(prefix="seedrail-index-") as folder:
            index = Path(folder) / "index"
            self.run_git("read-tree", base, index=index)
            rows = [f"0 {'0' * len(base)}\t{p}\0" for p in previous.keys() - files.keys()]
            for path, text in check_files(files).items():
                if previous.get(path) != text:
                    blob = (
                        self.run_git("hash-object", "-w", "--stdin", data=text.encode())
                        .decode()
                        .strip()
                    )
                    rows.append(f"100644 {blob}\t{path}\0")
            self.run_git(
                "update-index", "-z", "--index-info", data="".join(rows).encode(), index=index
            )
            tree = self.run_git("write-tree", index=index).decode().strip()
            return (
                self.run_git(
                    "commit-tree",
                    tree,
                    "-p",
                    base,
                    "-F",
                    "-",
                    author=author,
                    data=check_content(message).encode(),
                )
                .decode()
                .strip()
            )

    def move_branch(self, branch: str, old: str, target: str) -> None:
        """Advance only an unoccupied managed branch by compare-and-swap.

        :param branch: Service-generated branch.
        :param old: Expected branch head.
        :param target: Journaled commit.
        :returns: None.
        :raises ProtocolError: The branch is checked out or moved.
        """
        ref = "refs/heads/" + branch
        if "branch " + ref in self.run_git("worktree", "list", "--porcelain").decode().splitlines():
            raise ProtocolError("branch_checked_out")
        self.run_git(
            "update-ref",
            "--no-deref",
            "--stdin",
            data=(f"verify refs/heads/main {self.head}\nupdate {ref} {target} {old}\n").encode(),
        )
