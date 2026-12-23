"""Protocol directories and the CVM subprocess client."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, List, Optional

from pydantic import BaseModel

from .config import CvmConfig
from .copland import empty_evidence, inject_asp_args, normalize_term

PROTOCOL_FILES = ("term.json", "session.json", "manifest.json")


class CvmError(RuntimeError):
    """CVM invocation failed before producing a parseable response."""


class ProtocolDir(BaseModel):
    """A protocol directory: the bare measurement term, its target map, the
    session and the manifest. Written by offline tooling, read here."""

    protocol_id: str
    path: str
    term: dict
    session: dict
    manifest: dict
    asp_args: dict = {}
    specification: Optional[str] = None  # the archived specification meta.json names, if any

    @classmethod
    def load(cls, path: str | Path, protocol_id: Optional[str] = None) -> "ProtocolDir":
        base = Path(path)

        def _read(name: str, required: bool = True):
            p = base / name
            if not p.is_file():
                if required:
                    raise FileNotFoundError(f"{p} missing from protocol dir")
                return None
            return json.loads(p.read_text())

        asp_args = _read("asp_args.json", required=False) or {}
        # a target stamped with another id would misattribute every verdict
        for asp_id, targets in asp_args.items():
            for targ_id, args in targets.items():
                stamped = isinstance(args, dict) and args.get("asp_targid")
                if stamped and stamped != targ_id:
                    raise ValueError(f"{base}: target '{targ_id}' carries asp_targid '{stamped}'")
        # meta.json may give the chain id (ids hold slashes, directory names do not) and the specification
        meta = _read("meta.json", required=False) or {}
        specification = (base / meta["specification"]).read_text() if meta.get("specification") else None
        return cls(protocol_id=protocol_id or meta.get("id") or base.name, path=str(base), term=_read("term.json"),
                   session=_read("session.json"), manifest=_read("manifest.json"), asp_args=asp_args, specification=specification)

    @property
    def plc(self) -> str:
        return self.session.get("Session_Plc", "P0")

    def measurement_term(self) -> dict:
        """`M` with its args injected and reduced to what the CVM decodes."""
        return normalize_term(inject_asp_args(self.term, self.asp_args))

    def request(self, term: Optional[dict] = None, evidence: Optional[list] = None) -> dict:
        """A ProtocolRunRequest over `term` (default: the bare measurement term)."""
        return {
            "TYPE": "REQUEST", "ACTION": "RUN", "REQ_PLC": self.plc, "TO_PLC": self.plc,
            "TERM": term if term is not None else self.measurement_term(),
            "EVIDENCE": evidence if evidence is not None else empty_evidence(),
            "ATTESTATION_SESSION": self.session,
        }

    def target_records(self) -> List[dict]:
        return [{"asp_id": a, "targ_id": t, "args": args}
                for a, targets in self.asp_args.items() for t, args in targets.items()]


class CvmClient(ABC):
    """Runs one request on one manifest; the only thing the ledger asks of the CVM."""

    @abstractmethod
    def run(self, manifest: dict, request: dict) -> dict:
        """The parsed ProtocolRunResponse dict."""


class CvmSubprocessClient(CvmClient):
    def __init__(self, config: Optional[CvmConfig] = None):
        self.config = config or CvmConfig()

    @staticmethod
    def _write_temp(data: Any, suffix: str) -> str:
        fd, path = tempfile.mkstemp(suffix=suffix, prefix="cvm_ledger_")
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        return path

    def run(self, manifest: dict, request: dict) -> dict:
        manifest_path = self._write_temp(manifest, "_manifest.json")
        request_path = self._write_temp(request, "_request.json")
        try:
            cmd = [self.config.cvm_binary, "--manifest_file", manifest_path, "--req_file", request_path,
                   "--asp_bin", self.config.asp_bin, "--log_level", self.config.log_level,
                   "--cvm_binary", self.config.cvm_binary]
            env = None
            if self.config.path_prepend:
                env = dict(os.environ)
                env["PATH"] = ":".join(self.config.path_prepend + [env.get("PATH", "")])
            result = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                    timeout=self.config.timeout_s, env=env)
            stdout = result.stdout.strip()
            if not stdout:
                raise CvmError(f"CVM produced no output (exit {result.returncode}); stderr: {result.stderr.strip()}")
            try:
                return json.loads(stdout)
            except json.JSONDecodeError as e:
                raise CvmError(f"CVM output was not valid JSON: {e}; raw: {stdout[:500]}")
        finally:
            os.unlink(manifest_path)
            os.unlink(request_path)
