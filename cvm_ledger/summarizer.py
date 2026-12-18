"""
Interpretation of an appraisal package by the verified appraisal summary.

copland-evidence-tools (Rocq, CakeML-extracted) re-partitions the flat RawEv
into one entry per appraisal event with a machine-checked theorem: every slot
accounted for, each entry's appraiser the session-declared companion of its
measurement. Python only reads each entry: slot 0 decoded as "" is a pass,
anything else the reason; the target id is the appraised event's asp_targid,
or `nonce_<id>` for a `check_nonce` row over a nonce. The same tool's
`NonceSlot` extracts the nonce a package is keyed by (design.md §14). The
tool reads its request from a file: real evidence exceeds the CakeML argv
buffer. Its summary JSON repeats keys for repeated ASP ids, so it is parsed
as pairs.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import tempfile
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel

from .common import NONCE_BYTES, LedgerError, nonce_targid
from .ledger import appraised_node, is_prov_asp, prov_slot_name


class Component(BaseModel):
    """One appraised event."""

    appr_asp: str
    target_asp: str
    targ_id: Optional[str] = None
    passed: bool
    reason: str = ""
    args: dict = {}


class SummaryError(LedgerError):
    """The summarizer refused or failed: the appraisal fails closed."""


def decode_verdict(raw: str) -> tuple:
    try:
        decoded = base64.b64decode(raw).decode()
    except Exception:
        decoded = raw
    return (True, "") if decoded == "" else (False, decoded)


def component_id(asp_id: str, args: dict) -> Optional[str]:
    """What a component is attributed to: the prov slot name for a prov event, else its asp_targid."""
    if is_prov_asp(asp_id):
        return prov_slot_name(asp_id, args)
    return args.get("asp_targid") or None


def _appraised(et: Any) -> tuple:
    """(appraised ASP id, its args) from an entry's EvidenceT: the top node is
    the appraisal event carrying the appraised measurement's args."""
    if isinstance(et, dict) and et.get("EvidenceT_CONSTRUCTOR") == "asp_evt":
        body = et.get("EvidenceT_BODY", [])
        params = body[1] if len(body) > 1 else {}
        args = dict(params.get("ASP_ARGS") or {})
        sub = body[2] if len(body) > 2 else None
        if isinstance(sub, dict) and sub.get("EvidenceT_CONSTRUCTOR") == "asp_evt":
            return sub["EvidenceT_BODY"][1].get("ASP_ID", "unknown"), args
        return "unknown", args
    return "unknown", {}


def _plain(obj: Any) -> Any:
    if isinstance(obj, list) and obj and all(isinstance(x, tuple) and len(x) == 2 for x in obj):
        return {k: _plain(v) for k, v in obj}
    if isinstance(obj, list):
        return [_plain(x) for x in obj]
    return obj


class Summarizer(ABC):
    @abstractmethod
    def summarize(self, response: dict, session: dict) -> List[Component]:
        """One Component per appraisal event of `response`'s package, or raise SummaryError."""

    @abstractmethod
    def evidence_type(self, term: dict, evidence: list, session: dict) -> dict:
        """The EvidenceT `term` yields from `evidence` under `session`, or raise SummaryError."""

    @abstractmethod
    def nonce_slot(self, payload: list, session: dict) -> Tuple[int, bytes]:
        """(nonce id, nonce bytes) of a package of one of the ledger's two shapes, or raise SummaryError."""

    @abstractmethod
    def prov_digests(self, manifest: dict, session: dict, term: dict, evidence: list) -> Dict[str, str]:
        """The CVM's `prov:input` values for these four request documents, base64 by
        `manifest`/`session`/`term`/`evidence`: the ledger's goldens for those slots."""


class EvidenceTypeMismatch(LedgerError):
    """The packaged evidence type is not what the term and input evidence yield."""


def check_evidence_type(payload: list, term: dict, evidence: list, session: dict, summarizer: Summarizer) -> None:
    """A package's EvidenceT is a function of its archived term, input evidence
    and session: recompute it and refuse a package whose type differs."""
    from .common import canonical_json
    want = summarizer.evidence_type(term, evidence, session)
    if canonical_json(want) != canonical_json(payload[1]):
        raise EvidenceTypeMismatch("the package's evidence type is not what its term and input evidence yield")


class IllTypedTerm(LedgerError):
    pass


def check_term_typed(term: dict, evidence: list, session: dict, summarizer: Summarizer) -> dict:
    """The CVM runs any term; the type system (which the summary and the type
    check rest on) refuses some, e.g. an EXTEND/InNone ASP over non-empty
    evidence. Ask before a run is spent."""
    try:
        return summarizer.evidence_type(term, evidence, session)
    except SummaryError as e:
        raise IllTypedTerm("the term has no evidence type under its session, so no package of it could be "
                           "summarized or type-checked (an EXTEND/InNone ASP such as hashfile must receive "
                           f"empty evidence: sequence them with bseq, not lseq); {e}") from e


def nonce_key(payload: list, session: dict, summarizer: Summarizer, nonce_id: int) -> str:
    """The bundle id: hex of the nonce the verified extractor finds, which must be `nonce_evt nonce_id`."""
    try:
        nid, nonce = summarizer.nonce_slot(payload, session)
    except SummaryError as e:
        raise LedgerError(f"package has no nonce slot: {e}") from e
    if nid != nonce_id:
        raise LedgerError(f"the package is keyed by nonce_evt {nid}, not nonce_evt {nonce_id}")
    if len(nonce) != NONCE_BYTES:
        raise LedgerError(f"nonce length {len(nonce)} is not {NONCE_BYTES}")
    return nonce.hex()


class VerifiedSummarizer(Summarizer):
    def __init__(self, binary: str, timeout_s: int = 300):
        self.binary, self.timeout_s = binary, timeout_s

    def available(self) -> bool:
        return os.path.isfile(self.binary) and os.access(self.binary, os.X_OK)

    def _call(self, request: dict, what: str, pairs: bool = False) -> dict:
        """One request to the tool, parsed; `pairs` keeps objects as (key, value) lists, for the summary's repeated keys."""
        if not self.available():
            raise SummaryError(f"verified summarizer not found at {self.binary}")
        fd, req_path = tempfile.mkstemp(suffix=f"_{what}.json", prefix="cvm-ledger-")
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(request, f)
            proc = subprocess.run([self.binary, "--req_file", req_path], capture_output=True, text=True,
                                  timeout=self.timeout_s)
        finally:
            os.unlink(req_path)
        out = proc.stdout.strip()
        if proc.returncode != 0 or not out.startswith("{"):
            raise SummaryError(f"{what} failed: {(proc.stderr or out)[:300]}")
        top = dict(json.loads(out, object_pairs_hook=lambda p: p)) if pairs else json.loads(out)
        if not top.get("SUCCESS"):
            raise SummaryError(f"{what} refused the evidence: {out[:300]}")
        return top

    def evidence_type(self, term: dict, evidence: list, session: dict) -> dict:
        request = {"TYPE": "REQUEST", "ACTION": "TypeCheck", "ATTESTATION_SESSION": session, "TERM": term, "EVIDENCE": evidence}
        body = self._call(request, "typecheck")["PAYLOAD"].get("Option_Body")
        if body is None:
            raise SummaryError("typecheck gave no evidence type")
        return body

    def nonce_slot(self, payload: list, session: dict) -> Tuple[int, bytes]:
        request = {"TYPE": "REQUEST", "ACTION": "NonceSlot", "ATTESTATION_SESSION": session, "EVIDENCE": payload}
        body = self._call(request, "nonce_slot")["PAYLOAD"]
        try:
            return int(body["id"]), base64.b64decode(body["value"]["RawEv"][0])
        except (KeyError, IndexError, TypeError, ValueError) as e:
            raise SummaryError(f"nonce_slot gave no (id, value): {e}") from e

    def prov_digests(self, manifest: dict, session: dict, term: dict, evidence: list) -> Dict[str, str]:
        request = {"TYPE": "REQUEST", "ACTION": "ProvDigest", "MANIFEST": manifest, "ATTESTATION_SESSION": session,
                   "TERM": term, "EVIDENCE": evidence}
        body = self._call(request, "prov_digest")["PAYLOAD"]
        if set(body) != {"manifest", "session", "term", "evidence"}:
            raise SummaryError(f"prov_digest returned {sorted(body)}")
        return body

    def summarize(self, response: dict, session: dict) -> List[Component]:
        payload = response.get("PAYLOAD")
        if not isinstance(payload, list) or len(payload) < 2:
            raise SummaryError("response has no evidence payload to summarize")
        top = self._call({"TYPE": "REQUEST", "ACTION": "APPSUMM", "ATTESTATION_SESSION": session, "EVIDENCE": payload}, "summarizer", pairs=True)
        results: List[Component] = []
        slots = 0
        for aid, inner in top["PAYLOAD"]:
            for appr_id, pair in inner:
                et_pairs, rawev = pair
                et = _plain(et_pairs)
                rv = dict(rawev)["RawEv"]
                slots += len(rv)
                passed, reason = decode_verdict(rv[0] if rv else "")
                judged = appraised_node(et)  # the spec wraps a judged nonce in its split's path
                if isinstance(judged, dict) and judged.get("EvidenceT_CONSTRUCTOR") == "nonce_evt":
                    results.append(Component(appr_asp=appr_id, target_asp=aid, targ_id=nonce_targid(int(judged["EvidenceT_BODY"])),
                                             passed=passed, reason=reason))
                    continue
                target_asp, args = _appraised(et)
                results.append(Component(appr_asp=appr_id, target_asp=target_asp if target_asp != "unknown" else aid,
                                         targ_id=component_id(aid, args), passed=passed, reason=reason, args=args))
        original = len(payload[0].get("RawEv", []))
        if slots != original:
            raise SummaryError(f"summary slot accounting mismatch: entries carry {slots}, response has {original}")
        return results


def overall(components: List[Component]) -> bool:
    """Pass iff there is at least one component and none failed."""
    return bool(components) and all(c.passed for c in components)
