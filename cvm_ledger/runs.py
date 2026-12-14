"""
Measurement runs and their publication.

    measurement run   lseq (prov (bseq left_path (asp generate_nonce) M)) SIG
                      -> the raw signed package: the executor's provenance
                         slots, the nonce, one measurement per target each
                         beside the digest of the binary that made it, the
                         signature. `M` is the protocol directory's bare term.

The package becomes one `bundle` record keyed by the sha256 of its nonce,
with the package and the four inputs it ran on archived content-addressed
under the state directory. Nothing here judges: `appraise.py` does.
"""

from __future__ import annotations

import copy
import gzip
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from .bundle_dir import Bundle
from .common import DuplicateNonceError, EvidenceLayoutError, LedgerError, assurance_at_least, canonical_json, sha256_hex
from .config import LedgerConfig, load_appraiser_id, tool_version
from .copland import empty_evidence
from .cvm import CvmClient, ProtocolDir
from .ledger import (
    ACTION_RUN,
    NONCE_ASP,
    NONCE_TARGID,
    PROV_ASP_COMPS,
    PROV_ASP_TYPES,
    BlobRef,
    BundleRecord,
    Ledger,
    Location,
    NonceInfo,
    PackageDescription,
    RequestFiles,
    describe_package,
    is_prov_asp,
)

NONCE_BYTES = 32
NONCE_ARGS = {"asp_targid": NONCE_TARGID, "bytes": NONCE_BYTES}

# Session additions every ledger run needs; REPLACE for hashevidence so a
# binding is one slot. The prov ids are served by the CVM itself and are
# typed here only so packages lay out.
LEDGER_ASP_TYPES: Dict[str, dict] = {
    NONCE_ASP: {"FWD": {"FWD": "EXTEND", "_BODY": 1, "EvInSig": "NONE"}, "ATTRS": []},
    "nonce_appr": {"FWD": {"FWD": "REPLACE", "_BODY": 1}, "ATTRS": []},
    "hashevidence": {"FWD": {"FWD": "REPLACE", "_BODY": 1}, "ATTRS": []},
    "magic_appr": {"FWD": {"FWD": "REPLACE", "_BODY": 1}, "ATTRS": []},
    "goldenbytes_appr": {"FWD": {"FWD": "REPLACE", "_BODY": 1}, "ATTRS": []},
    **PROV_ASP_TYPES,
}
LEDGER_ASP_COMPS: Dict[str, str] = {NONCE_ASP: "nonce_appr", "hashevidence": "goldenbytes_appr", **PROV_ASP_COMPS}
LEDGER_ASPS = sorted(a for a in LEDGER_ASP_TYPES if not is_prov_asp(a))

SIG = {"TERM_CONSTRUCTOR": "asp", "TERM_BODY": {"ASP_CONSTRUCTOR": "SIG"}}
APPR = {"TERM_CONSTRUCTOR": "asp", "TERM_BODY": {"ASP_CONSTRUCTOR": "APPR"}}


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


def ledger_session(session: dict) -> dict:
    s = copy.deepcopy(session)
    ctx = s.setdefault("Session_Context", {})
    ctx.setdefault("ASP_Types", {}).update(copy.deepcopy(LEDGER_ASP_TYPES))
    ctx.setdefault("ASP_Comps", {}).update(LEDGER_ASP_COMPS)
    return s


def ledger_manifest(manifest: dict) -> dict:
    m = copy.deepcopy(manifest)
    m["ASPS"] = sorted(set(m.get("ASPS", [])) | set(LEDGER_ASPS))
    return m


def ledger_protocol(protocol: ProtocolDir) -> ProtocolDir:
    """A copy whose session and manifest carry the ledger ASPs; the directory is untouched."""
    return protocol.model_copy(update={"session": ledger_session(protocol.session),
                                       "manifest": ledger_manifest(protocol.manifest)})


def measurement_term(protocol: ProtocolDir) -> dict:
    """`lseq (prov (bseq left_path (asp generate_nonce) M)) SIG`: the CVM
    records its own provenance and one digest per dispatched ASP under the
    signature; `sig` runs outside the block and is vouched for by verifying."""
    m = protocol.measurement_term()
    check_bare(m)
    return lseq(prov(bseq("left_path", asp(NONCE_ASP, dict(NONCE_ARGS)), m)), SIG)


def measurement_request(lp: ProtocolDir) -> dict:
    """`lp` must be `ledger_protocol(...)`."""
    return lp.request(term=measurement_term(lp), evidence=empty_evidence())


# ── archive: content-addressed blobs under the state dir ─────────────────────


def blob_root(config: LedgerConfig) -> Path:
    return Path(os.path.expanduser(config.state_dir)) / config.blob_dir


def _store(root: Path, data: bytes, ext: str, encoding: str) -> BlobRef:
    sha = sha256_hex(data)
    path = root / f"{sha}{ext}"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(data)
    return BlobRef(blob_sha256=sha, blob_bytes=len(data), encoding=encoding, locations=[Location(store="local", path=str(path))])


def archive_response(response: dict, config: LedgerConfig) -> BlobRef:
    """The CVM response, gzipped, content-addressed."""
    return _store(blob_root(config), gzip.compress(json.dumps(response).encode("utf-8"), mtime=0), ".json.gz", "gzip+json")


def request_files(request: dict, manifest: dict, config: LedgerConfig) -> RequestFiles:
    """The four inputs as sent, canonical `json` blobs; a run of them
    reproduces the package's `input:*` slots."""
    root = blob_root(config)
    parts = {"manifest": manifest, "session": request["ATTESTATION_SESSION"], "term": request["TERM"], "evidence": request["EVIDENCE"]}
    return RequestFiles(**{k: _store(root, canonical_json(v), ".json", "json") for k, v in parts.items()})


def resolve_local(ref: BlobRef) -> Optional[bytes]:
    """The bytes of a blob by its `local` location, or None; refuses bytes whose hash is not the ref's."""
    for loc in ref.locations:
        if loc.store != "local":
            continue
        for cand in (Path(loc.path), Path.cwd() / loc.path):
            if cand.is_file():
                data = cand.read_bytes()
                if sha256_hex(data) != ref.blob_sha256:
                    raise LedgerError(f"{cand} does not hash to the ledger's {ref.blob_sha256}")
                return data
    return None


def fetch_package(ledger: Ledger, bid: str) -> Tuple[BundleRecord, list, dict]:
    """A stored bundle's record, package and the session it ran under."""
    rec = ledger.get(bid)
    blob = resolve_local(rec.blob)
    if blob is None:
        raise LedgerError(f"no location of bundle {bid} resolves on this host")
    obj = json.loads(gzip.decompress(blob) if rec.blob.encoding.startswith("gzip") else blob)
    payload = obj["PAYLOAD"] if isinstance(obj, dict) and "PAYLOAD" in obj else obj
    if rec.request is None:
        raise LedgerError(f"bundle {bid} archived no request")
    sess = resolve_local(rec.request.session)
    if sess is None:
        raise LedgerError(f"the session blob of bundle {bid} does not resolve on this host")
    return rec, payload, json.loads(sess)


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


def describe(bundle: Bundle) -> PackageDescription:
    """The package laid out under the session it was sent; refuses one with no nonce."""
    try:
        desc = describe_package(bundle.payload, bundle.session)
    except EvidenceLayoutError as e:
        raise LedgerError(f"package not describable: {e}") from e
    if desc.bid is None or desc.nonce_b64 is None:
        raise LedgerError("package carries no generate_nonce event")
    return desc


def assurance_exception(desc: PackageDescription, config: LedgerConfig, protocol_id: str) -> Optional[str]:
    """None when the package meets the minimum, the configured reason when
    an exception covers the protocol; refuses otherwise."""
    if assurance_at_least(desc.assurance, config.min_assurance):
        return None
    reason = config.assurance_exceptions.get(protocol_id)
    if reason is None:
        raise LedgerError(f"assurance {desc.assurance} below minimum {config.min_assurance} (no exception for {protocol_id})")
    return reason


def measurement_record(bundle: Bundle, desc: PackageDescription, config: LedgerConfig) -> BundleRecord:
    if desc.span_for("hashevidence") is not None:
        raise LedgerError("measurement bundle: package carries a hashevidence binding (is it an appraisal?)")
    return BundleRecord(
        bid=desc.bid, role="measurement", protocol_id=bundle.meta.protocol_id,
        response_sha256=desc.response_sha256, blob=archive_response(bundle.response, config),
        rawev_count=desc.rawev_count, rawev_sha256=desc.rawev_sha256,
        nonce=NonceInfo(asp=desc.nonce.asp, b64=desc.nonce_b64), signature=desc.signature,
        exception_reason=assurance_exception(desc, config, bundle.meta.protocol_id),
        request=request_files(bundle.request, bundle.manifest, config), **record_env(config))


# ── the acts ─────────────────────────────────────────────────────────────────


def run_measurement(client: CvmClient, protocol: ProtocolDir) -> Bundle:
    """Run the wrapped term on the CVM; the bundle is described, not judged."""
    lp = ledger_protocol(protocol)
    request = measurement_request(lp)
    response = client.run(lp.manifest, request)
    bundle = Bundle.of_run(protocol.protocol_id, lp.manifest, request, response)
    describe(bundle)
    return bundle


def publish_measurement(bundle: Bundle, ledger: Ledger, config: LedgerConfig) -> BundleRecord:
    """`bundle/<bid>` in one transaction; the same package gives the same bid
    and is refused the second time."""
    if bundle.meta.role != "measurement":
        raise LedgerError(f"publish_measurement: bundle role is {bundle.meta.role}")
    rec = measurement_record(bundle, describe(bundle), config)
    if ledger.exists(f"bundle/{rec.bid}"):
        raise DuplicateNonceError(f"bundle {rec.bid} is already in the ledger")
    ledger.commit_bundles([rec])
    return rec
