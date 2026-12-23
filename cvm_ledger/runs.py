"""
Measurement runs and their publication.

    measurement run   lseq (bseq left_path cpy (prov M)) SIG  over  nonce_evt 1
                      -> the raw signed package: the nonce this tool issued,
                         beside the executor's provenance slots and one
                         measurement per target each beside the digest of
                         the binary that made it, under the signature. `M`
                         is the protocol directory's bare term.

The package becomes one `bundle` record keyed by its nonce (hex), which the
verified `NonceSlot` extractor reads back out of the package; the package
and the four inputs it ran on are archived content-addressed under the
state directory. Nothing here judges: `appraise.py` does.
"""

from __future__ import annotations

import base64
import copy
import gzip
import hashlib
import json
import os
import secrets
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from .bundle_dir import Bundle
from .common import APPRAISAL_NONCE_ID, CHECK_NONCE_ASP, MEASUREMENT_NONCE_ID, NONCE_BYTES, EvidenceLayoutError, LedgerError, canonical_json
from .config import LedgerConfig, load_appraiser_id, tool_version
from .summarizer import Summarizer, check_evidence_type, check_term_typed, nonce_key
from .copland import nonce_evidence
from .cvm import CvmClient, ProtocolDir
from .spec import Specification
from .ledger import (
    ACTION_RUN,
    PROV_ASP_COMPS,
    PROV_ASP_TYPES,
    BlobRef,
    BlobStore,
    BundleRecord,
    Ledger,
    PackageDescription,
    RequestFiles,
    describe_package,
    is_prov_asp,
)

# Session additions every ledger run needs; REPLACE for hashevidence so a
# binding is one slot; check_nonce keeps the nonce it judged (EXTEND). The
# prov ids are served by the CVM itself and are typed here only so packages
# lay out.
LEDGER_ASP_TYPES: Dict[str, dict] = {
    CHECK_NONCE_ASP: {"FWD": {"FWD": "EXTEND", "_BODY": 1, "EvInSig": "ALL"}, "ATTRS": []},
    "hashevidence": {"FWD": {"FWD": "REPLACE", "_BODY": 1}, "ATTRS": []},
    "magic_appr": {"FWD": {"FWD": "REPLACE", "_BODY": 1}, "ATTRS": []},
    "goldenbytes_appr": {"FWD": {"FWD": "REPLACE", "_BODY": 1}, "ATTRS": []},
    **PROV_ASP_TYPES,
}
LEDGER_ASP_COMPS: Dict[str, str] = {"hashevidence": "goldenbytes_appr", **PROV_ASP_COMPS}
LEDGER_ASPS = sorted(a for a in LEDGER_ASP_TYPES if not is_prov_asp(a))

SIG = {"TERM_CONSTRUCTOR": "asp", "TERM_BODY": {"ASP_CONSTRUCTOR": "SIG"}}
APPR = {"TERM_CONSTRUCTOR": "asp", "TERM_BODY": {"ASP_CONSTRUCTOR": "APPR"}}
CPY = {"TERM_CONSTRUCTOR": "asp", "TERM_BODY": {"ASP_CONSTRUCTOR": "CPY"}}


def draw_nonce() -> bytes:
    return secrets.token_bytes(NONCE_BYTES)


# ── term constructors ────────────────────────────────────────────────────────


def asp(asp_id: str, args: dict) -> dict:
    return {"TERM_CONSTRUCTOR": "asp", "TERM_BODY": {"ASP_CONSTRUCTOR": "ASPC", "ASP_BODY": {"ASP_ID": asp_id, "ASP_ARGS": args}}}


def lseq(a: dict, b: dict) -> dict:
    return {"TERM_CONSTRUCTOR": "lseq", "TERM_BODY": [a, b]}


def bseq(sp: str, a: dict, b: dict) -> dict:
    return {"TERM_CONSTRUCTOR": "bseq", "TERM_BODY": [sp, a, b]}


def prov(t: dict) -> dict:
    return {"TERM_CONSTRUCTOR": "prov", "TERM_BODY": t}


def term_constructors(t: Any) -> set:
    """Every ASP_CONSTRUCTOR and TERM_CONSTRUCTOR a term uses."""
    out: set = set()
    if not isinstance(t, dict):
        return out
    out.add(t.get("TERM_CONSTRUCTOR"))
    body = t.get("TERM_BODY")
    if t.get("TERM_CONSTRUCTOR") == "asp" and isinstance(body, dict):
        out.add(body.get("ASP_CONSTRUCTOR"))
        return out
    for x in (body if isinstance(body, list) else [body]):
        out |= term_constructors(x)
    return out


def check_bare(term: dict) -> None:
    """A protocol directory holds the bare measurement term: the wrapper adds
    the nonce, `prov` and `SIG`, and the appraisal run adds `APPR`."""
    found = term_constructors(term) & {"SIG", "APPR", "prov"}
    if found:
        raise LedgerError(f"protocol term carries {', '.join(sorted(found))}; a protocol dir holds the bare measurement term")


# ── the ledger's view of a protocol ──────────────────────────────────────────


def canonical_order(obj: Any) -> Any:
    """The same JSON, keys sorted at every depth: what the archive holds. A
    session is sent in this order because the verified tools compare ASP
    args structurally, so the CVM must copy them into the package in the
    order the archived session has."""
    return json.loads(canonical_json(obj))


def ledger_session(session: dict) -> dict:
    s = copy.deepcopy(session)
    ctx = s.setdefault("Session_Context", {})
    ctx.setdefault("ASP_Types", {}).update(copy.deepcopy(LEDGER_ASP_TYPES))
    ctx.setdefault("ASP_Comps", {}).update(LEDGER_ASP_COMPS)
    return canonical_order(s)


def ledger_manifest(manifest: dict) -> dict:
    m = copy.deepcopy(manifest)
    m["ASPS"] = sorted(set(m.get("ASPS", [])) | set(LEDGER_ASPS))
    return m


def ledger_protocol(protocol: ProtocolDir) -> ProtocolDir:
    """A copy whose session and manifest carry the ledger ASPs; the directory is untouched."""
    return protocol.model_copy(update={"session": ledger_session(protocol.session),
                                       "manifest": ledger_manifest(protocol.manifest)})


def measurement_term(protocol: ProtocolDir) -> dict:
    """`lseq (bseq left_path cpy (prov M)) SIG` over `nonce_evt 1`: `cpy`
    carries the issued nonce through on the left, the CVM records its own
    provenance and one digest per dispatched ASP on the right, `sig` runs
    outside the block and is vouched for by verifying."""
    m = protocol.measurement_term()
    check_bare(m)
    return lseq(bseq("left_path", CPY, prov(m)), SIG)


def measurement_request(lp: ProtocolDir) -> dict:
    """`lp` must be `ledger_protocol(...)`; a fresh nonce is drawn per request."""
    return lp.request(term=measurement_term(lp), evidence=nonce_evidence(draw_nonce(), MEASUREMENT_NONCE_ID))


# ── archive ──────────────────────────────────────────────────────────────────


def archive_response(response: dict, store: BlobStore) -> BlobRef:
    """The CVM response, gzipped, content-addressed."""
    return store.put(gzip.compress(json.dumps(response).encode("utf-8"), mtime=0), "gzip+json")


def request_files(request: dict, manifest: dict, store: BlobStore) -> RequestFiles:
    """The four inputs as sent, canonical `json` blobs; a run of them
    reproduces the package's `input:*` slots."""
    parts = {"manifest": manifest, "session": request["ATTESTATION_SESSION"], "term": request["TERM"], "evidence": request["EVIDENCE"]}
    return RequestFiles(**{k: store.put(canonical_json(v), "json") for k, v in parts.items()})


def fetch_package(ledger: Ledger, bid: str) -> Tuple[BundleRecord, list, dict]:
    """A stored bundle's record, package and the session it ran under."""
    rec = ledger.get(bid)
    payload = ledger.blobs.package(rec)
    if payload is None:
        raise LedgerError(f"the package of bundle {bid} is not in this ledger's blob store")
    if rec.request is None:
        raise LedgerError(f"bundle {bid} archived no request")
    session = ledger.blobs.request_input(rec, "session")
    if not isinstance(session, dict):
        raise LedgerError(f"the session of bundle {bid} is not in this ledger's blob store")
    return rec, payload, session


# ── records ──────────────────────────────────────────────────────────────────


def key_fingerprint(path: str) -> str:
    """`sha256:<hex>` of the verifying public key file, "" when absent."""
    try:
        return "sha256:" + hashlib.sha256(Path(os.path.expanduser(path)).read_bytes()).hexdigest()
    except OSError:
        return ""


def record_env(config: LedgerConfig) -> Dict[str, str]:
    return dict(committer_fp=key_fingerprint(config.verify_key_path), tool_version=tool_version(),
                appraiser_id=config.appraiser_id or load_appraiser_id(config.state_dir))


def issued_nonce(request: dict) -> bytes:
    """The nonce a request was keyed by: slot 0 of its input evidence, for both shapes."""
    try:
        return base64.b64decode(request["EVIDENCE"][0]["RawEv"][0])
    except (KeyError, IndexError, TypeError, ValueError) as e:
        raise LedgerError("the request's input evidence carries no nonce in slot 0") from e


def describe(bundle: Bundle, summarizer: Summarizer) -> PackageDescription:
    """The package laid out under the session it was sent, keyed by the nonce
    the verified extractor finds in it. The convention: every bundle is
    signed and keyed by the nonce its request issued; one that is not is
    refused, and so is one whose evidence type is not what its term and
    input evidence yield."""
    try:
        desc = describe_package(bundle.payload, bundle.session)
    except EvidenceLayoutError as e:
        raise LedgerError(f"package not describable: {e}") from e
    if desc.signature is None:
        raise LedgerError("package carries no signature event: every bundle is signed")
    check_evidence_type(bundle.payload, bundle.request["TERM"], bundle.request["EVIDENCE"], bundle.session, summarizer)
    nonce_id = APPRAISAL_NONCE_ID if bundle.meta.role == "appraisal" else MEASUREMENT_NONCE_ID
    desc.bid = nonce_key(bundle.payload, bundle.session, summarizer, nonce_id)
    desc.nonce_id = nonce_id
    if desc.bid != issued_nonce(bundle.request).hex():
        raise LedgerError("the package's nonce is not the one its request issued")
    return desc


def measurement_record(bundle: Bundle, desc: PackageDescription, ledger: Ledger, config: LedgerConfig) -> BundleRecord:
    if desc.span_for("hashevidence") is not None:
        raise LedgerError("measurement bundle: package carries a hashevidence binding (is it an appraisal?)")
    return BundleRecord(
        bid=desc.bid, role="measurement", protocol_id=bundle.meta.protocol_id,
        response_sha256=desc.response_sha256, blob=archive_response(bundle.response, ledger.blobs),
        rawev_count=desc.rawev_count, rawev_sha256=desc.rawev_sha256, signature=desc.signature,
        request=request_files(bundle.request, bundle.manifest, ledger.blobs),
        specification=ledger.blobs.put(bundle.specification.encode(), "json") if bundle.specification is not None else None,
        **record_env(config))


# ── the acts ─────────────────────────────────────────────────────────────────


def run_measurement(client: CvmClient, protocol: ProtocolDir, summarizer: Summarizer) -> Bundle:
    """Run the wrapped term on the CVM; the bundle is described, not judged."""
    if protocol.specification is not None:  # a target the specification lacks would have no chain to be judged against
        Specification.from_archive(protocol.specification).check_protocol(
            protocol.protocol_id, [(t["asp_id"], t["targ_id"]) for t in protocol.target_records()],
            (protocol.session.get("Session_Context") or {}).get("ASP_Comps") or {})
    lp = ledger_protocol(protocol)
    request = measurement_request(lp)
    check_term_typed(request["TERM"], request["EVIDENCE"], request["ATTESTATION_SESSION"], summarizer)
    response = client.run(lp.manifest, request)
    bundle = Bundle.of_run(protocol.protocol_id, lp.manifest, request, response, specification=protocol.specification)
    describe(bundle, summarizer)
    return bundle


def publish_measurement(bundle: Bundle, ledger: Ledger, config: LedgerConfig, summarizer: Summarizer) -> BundleRecord:
    """`bundle/<bid>` in one transaction; the same package gives the same bid
    and is refused the second time."""
    if bundle.meta.role != "measurement":
        raise LedgerError(f"publish_measurement: bundle role is {bundle.meta.role}")
    rec = measurement_record(bundle, describe(bundle, summarizer), ledger, config)
    ledger.commit_bundles([rec])
    return rec
