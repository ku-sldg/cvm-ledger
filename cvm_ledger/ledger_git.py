"""The git backend: a FileLedger whose directory is a clone. `ledger.jsonl`
and `blobs/` are what is committed; reads follow `git pull --ff-only`, and a
sync's writes become one commit, pushed. The chain is the witness; `git
log` is the push history."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import List, Optional

from .common import LedgerError
from .ledger import FileLedger

_IDENT = ["-c", "user.name=cvm-ledger", "-c", "user.email=cvm-ledger@localhost"]


class GitLedger(FileLedger):
    def __init__(self, clone: str | Path, remote: str = "origin"):
        clone = Path(clone)
        if not (clone / ".git").exists():
            raise LedgerError(f"{clone} is not a git clone")
        self.remote = remote
        self._has_remote = remote in self._run(clone, "remote").split()
        self._pull(clone)
        super().__init__(clone)

    @staticmethod
    def _run(clone: Path, *args: str) -> str:
        proc = subprocess.run(["git", *_IDENT, "-C", str(clone), *args], capture_output=True, text=True)
        if proc.returncode != 0:
            raise LedgerError(f"git {args[0]} in {clone}: {(proc.stderr or proc.stdout).strip()[:300]}")
        return proc.stdout.strip()

    def git(self, *args: str) -> str:
        return self._run(self.dir, *args)

    def _pull(self, clone: Path) -> None:
        if self._has_remote and self._run(clone, "ls-remote", "--heads", self.remote):
            self._run(clone, "pull", "--ff-only", "--quiet", self.remote)

    def refresh(self) -> None:
        """Fast-forward from the remote, then index what arrived."""
        self._pull(self.dir)
        self._catch_up()

    def commit_and_push(self, message: str) -> Optional[str]:
        """One commit of the ledger and its blobs, pushed. None when nothing
        changed. A rejected push leaves the commit local; the next sync
        refreshes first, so rerunning it is the recovery."""
        ignore = self.dir / ".gitignore"
        if not ignore.exists():
            ignore.write_text(f"{self.LOCK}\n")
        self.git("add", "-A", "--", self.FILE, self.BLOBS, ".gitignore")
        if not self.git("status", "--porcelain", "--", self.FILE, self.BLOBS, ".gitignore"):
            return None
        self.git("commit", "--quiet", "-m", message)
        sha = self.git("rev-parse", "HEAD")
        if self._has_remote:
            try:
                self.git("push", "--quiet", self.remote, "HEAD")
            except LedgerError as e:
                raise LedgerError(f"push to {self.remote} rejected (the remote moved?): {e}; rerun the sync") from e
        return sha

    def db_name(self) -> str:
        return f"git:{self.dir.name}"

    def state(self) -> dict:
        s = super().state()
        s["kind"] = "git"
        try:
            s["commit"] = self.git("rev-parse", "HEAD")
        except LedgerError:
            s["commit"] = ""
        return s

    def log(self, n: int = 20) -> List[str]:
        try:
            return self.git("log", f"-{n}", "--format=%h %ci %s").splitlines()
        except LedgerError:
            return []
