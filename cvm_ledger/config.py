"""Configuration: environment `CVM_LEDGER_*`, never flags."""

from __future__ import annotations

import os
import secrets
from pathlib import Path
from typing import Dict, List, Optional

from pydantic import BaseModel, Field

from .common import AssuranceLevel

ENV = "CVM_LEDGER_"


def _env(name: str, default: str = "") -> str:
    return os.environ.get(ENV + name, default)


def _read_secret(path: str) -> str:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


def default_state_dir() -> str:
    return os.path.expanduser(_env("STATE_DIR", "~/.cvm-ledger"))


class CvmConfig(BaseModel):
    """How the CVM runs."""

    cvm_binary: str = Field(default_factory=lambda: _env(
        "CVM_BINARY", os.path.expanduser("~/Claude_workspace/cvm/_build/default/theories/cvm")))
    asp_bin: str = Field(default_factory=lambda: _env(
        "ASP_BIN", os.path.expanduser("~/Claude_workspace/asp-libs/target/release")))
    log_level: str = "Info"
    timeout_s: int = 1200
    # the verified appraisal summarizer (copland-evidence-tools); appraisal fails closed without it
    evidence_tools: str = Field(default_factory=lambda: _env(
        "EVIDENCE_TOOLS", os.path.expanduser("~/Claude_workspace/copland-evidence-tools/_build/default/theories/copland_evidence_tools")))
    # prepended to PATH for the CVM and its forked ASPs: command ASPs resolve
    # tools by name, and ~/Documents binaries are TCC-restricted on macOS
    path_prepend: List[str] = Field(default_factory=lambda: [
        p for p in _env("PATH_PREPEND", os.path.expanduser("~/Claude_workspace/bin")).split(":")
        if p and os.path.isdir(p)])


class LedgerConfig(BaseModel):
    """The ledger connection and the writer's identity."""

    host: str = Field(default_factory=lambda: _env("IMMUDB_HOST", "127.0.0.1"))
    port: int = Field(default_factory=lambda: int(_env("IMMUDB_PORT", "3322")))
    db: str = Field(default_factory=lambda: _env("IMMUDB_DB", "cvm_ledger"))
    user: str = Field(default_factory=lambda: _env("IMMUDB_USER", "cvm_ledger"))
    # CVM_LEDGER_IMMUDB_PASSWORD, else <state_dir>/immudb_password (never a value in code)
    password: str = Field(default_factory=lambda: _env("IMMUDB_PASSWORD")
                          or _read_secret(os.path.join(default_state_dir(), "immudb_password")))
    # a file ledger directory (ledger.jsonl, ledger.lock, blobs/) instead of immudb: one host, no server
    ledger_dir: Optional[str] = Field(default_factory=lambda: _env("DIR") or None)
    state_dir: str = Field(default_factory=default_state_dir)
    # the verifying public key (the copy baked into sig_appr); its fingerprint is every record's committer_fp
    verify_key_path: str = Field(default_factory=lambda: _env(
        "VERIFY_KEY", os.path.expanduser("~/Claude_workspace/asp-libs/common_files/unsecure_pub_key_dont_use.pem")))
    min_assurance: AssuranceLevel = "signed+nonce"
    assurance_exceptions: Dict[str, str] = {}  # protocol_id -> reason
    blob_dir: str = "blobs"  # immudb backend: the blob store under state_dir
    # where this ledger is replayed before any merge writes: a locator, normally git:<clone> with a GitHub origin
    backup: Optional[str] = Field(default_factory=lambda: _env("BACKUP") or None)
    appraiser_id: Optional[str] = None  # None: load or create under state_dir


def load_appraiser_id(state_dir: str) -> str:
    """The opaque, stable id of this installation: random, created once, never a hostname."""
    path = Path(state_dir) / "appraiser_id"
    if path.is_file():
        value = path.read_text().strip()
        if value:
            return value
    path.parent.mkdir(parents=True, exist_ok=True)
    value = "ap-" + secrets.token_hex(4)
    path.write_text(value + "\n")
    return value


def tool_version() -> str:
    try:
        from importlib.metadata import version

        return version("cvm-ledger")
    except Exception:
        return "0.0.0"
