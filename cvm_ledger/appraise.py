"""
Appraisal of a stored measurement bundle against a reference, and `attest`.

    appraisal run   lseq (bseq right_path (prov (asp generate_nonce))
                               (bseq both_paths (asp hashevidence) APPR)) SIG
                    initial evidence: the judged package, every event's
                    expectation (`golden_b64`) injected from the reference's
                    slot for the same target id or prov slot name.

The CVM judges; the verified summarizer reads its verdicts; this module
records them as one `appraisal` bundle pointing at the bundle it judged.
"""

from __future__ import annotations

import base64
import copy
import json
from typing import Any, Dict, List, Optional, Tuple

from .bundle_dir import Bundle
from .common import APPRAISER_NONCE_TARGID, NONCE_ASP, NONCE_TARGID, SIG_ASPS, EvidenceLayoutError, LedgerError, canonical_json
from .config import LedgerConfig
from .cvm import CvmClient, ProtocolDir
from .ledger import (
    BlessingRecord,
    BundleRecord,
    FailingComponent,
    GoldenProvenance,
    InputRef,
    Ledger,
    NonceInfo,
    Verdict,
    describe_package,
    slot_layout,
)
from .runs import (
    APPR,
    NONCE_BYTES,
    SIG,
    archive_response,
    asp,
    bseq,
    fetch_package,
    lseq,
    prov,
    publish_measurement,
    record_env,
    request_files,
    run_measurement,
)
from .summarizer import Component, Summarizer, component_id, overall, check_evidence_type

APPRAISER_NONCE_ARGS = {"asp_targid": APPRAISER_NONCE_TARGID, "bytes": NONCE_BYTES}
MISSING_GOLDEN_B64 = base64.b64encode(bytes(32)).decode()  # a target the reference lacks: cannot match
UNJUDGED_BY_GOLDEN = (NONCE_ASP, *SIG_ASPS)  # nonce_appr and sig_appr take no golden


def appraisal_term() -> dict:
    """The appraiser's nonce block sits beside the appraisal on the empty
    path: it is never judged (no golden was injected for it), and every
    EXTEND/InNone event receives empty evidence, as the type system requires."""
    return lseq(bseq("right_path", prov(asp(NONCE_ASP, dict(APPRAISER_NONCE_ARGS))),
                     bseq("both_paths", asp("hashevidence", {}), APPR)), SIG)


# ── the reference and its goldens ────────────────────────────────────────────


def reference(ledger: Ledger, protocol_id: str, against: Optional[str] = None) -> Tuple[str, BundleRecord]:
    """(key, record) of the measurement bundle whose slots are the goldens:
    `against` as a `blessing/<bid>` key or a measurement bid, else the
    protocol's latest blessing. Refuses a bundle of another protocol."""
    if against:
        if against.startswith("blessing/"):
            b = ledger.get_record(against)
            if not isinstance(b, BlessingRecord):
                raise LedgerError(f"no blessing at {against}")
            key, bid = against, b.bundle_bid
        else:
            key, bid = f"bundle/{against}", against
    else:
        b = ledger.head_blessing(protocol_id)
        if b is None:
            raise LedgerError(f"no blessing of {protocol_id}: bless a measurement or name --against")
        key, bid = f"blessing/{b.bundle_bid}", b.bundle_bid
    rec = ledger.get(bid)
    if rec.role != "measurement":
        raise LedgerError(f"reference {bid} is an {rec.role} bundle, not a measurement")
    if rec.protocol_id != protocol_id:
        raise LedgerError(f"reference {bid} is of protocol {rec.protocol_id}, not {protocol_id}")
    incidents = ledger.incidents_of(bid)
    if incidents:
        raise LedgerError(f"reference {bid} has {len(incidents)} nonce-reuse incident(s) against it; "
                          "its uniqueness is in question (bless another)")
    return key, rec


def goldens_of(ledger: Ledger, ref: BundleRecord) -> Dict[str, str]:
    """Base64 slot per target id and per prov slot name of the reference's package."""
    _rec, payload, session = fetch_package(ledger, ref.bid)
    desc = describe_package(payload, session)
    slots = desc.slots_by_target(payload[0]["RawEv"])
    return {k: v for k, v in slots.items() if k not in (NONCE_TARGID, APPRAISER_NONCE_TARGID)}


def inject_goldens(et: Any, goldens: Dict[str, str]) -> Any:
    """`golden_b64` into every judged event's args of the (unsigned) evidence
    type. A target the reference does not know gets a value that cannot
    match: a new file, a new binary, an unknown input, fails closed."""
    et = copy.deepcopy(et)

    def walk(n: Any) -> None:
        if not isinstance(n, dict):
            return
        c, b = n.get("EvidenceT_CONSTRUCTOR"), n.get("EvidenceT_BODY")
        if c == "asp_evt":
            params = b[1]
            asp_id = str(params.get("ASP_ID", ""))
            if asp_id not in UNJUDGED_BY_GOLDEN:
                args = dict(params.get("ASP_ARGS") or {})
                key = component_id(asp_id, args)
                if key is not None:
                    args["golden_b64"] = goldens.get(key, MISSING_GOLDEN_B64)
                    params["ASP_ARGS"] = args
            walk(b[2])
        elif c == "split_evt":
            walk(b[0]); walk(b[1])
        elif c in ("left_evt", "right_evt"):
            walk(b if isinstance(b, dict) else b[0])

    walk(et)
    return et


def goldens_used(et: Any) -> List[str]:
    """The targets whose events carry a golden: what an appraisal answered for."""
    out: List[str] = []

    def walk(n: Any) -> None:
        if not isinstance(n, dict):
            return
        c, b = n.get("EvidenceT_CONSTRUCTOR"), n.get("EvidenceT_BODY")
        if c == "asp_evt":
            params = b[1]
            args = params.get("ASP_ARGS") or {}
            if "golden_b64" in args:
                key = component_id(str(params.get("ASP_ID", "")), args)
                if key and key not in out:
                    out.append(key)
            walk(b[2])
        elif c == "split_evt":
            walk(b[0]); walk(b[1])
        elif c in ("left_evt", "right_evt"):
            walk(b if isinstance(b, dict) else b[0])

    walk(et)
    return sorted(out)


# ── the appraisal package ────────────────────────────────────────────────────


def _contains_asp(et: Any, asp_id: str) -> bool:
    if not isinstance(et, dict):
        return False
    c, b = et.get("EvidenceT_CONSTRUCTOR"), et.get("EvidenceT_BODY")
    if c == "asp_evt":
        return b[1].get("ASP_ID") == asp_id or _contains_asp(b[2], asp_id)
    if c == "split_evt":
        return _contains_asp(b[0], asp_id) or _contains_asp(b[1], asp_id)
    if c in ("left_evt", "right_evt"):
        return _contains_asp(b if isinstance(b, dict) else b[0], asp_id)
    return False


def appraisal_branch(payload: list, session: dict) -> Tuple[dict, str]:
    """The APPR branch of an appraisal package as a response the summarizer
    type-checks, and the hex of the `hashevidence` binding beside it. Found
    by slot layout: the split whose left branch holds this run's
    `hashevidence` event, under whatever sits above (signature, nonce, the
    run's provenance block)."""
    et = payload[1]
    spans = slot_layout(et, session)
    hs = [s for s in spans if s.asp == "hashevidence" and not s.input]
    if len(hs) != 1:
        raise EvidenceLayoutError(f"appraisal package has {len(hs)} hashevidence events, expected 1")
    if hs[0].count != 1:
        raise EvidenceLayoutError("hashevidence is not typed REPLACE")

    def find(node: Any) -> Optional[Tuple[dict, dict]]:
        if not isinstance(node, dict):
            return None
        c, b = node.get("EvidenceT_CONSTRUCTOR"), node.get("EvidenceT_BODY")
        if c == "asp_evt":
            return None if b[1].get("ASP_ID") == "hashevidence" else find(b[2])
        if c == "split_evt":
            if _contains_asp(b[0], "hashevidence"):
                return b[0], b[1]
            return find(b[0]) or find(b[1])
        if c in ("left_evt", "right_evt"):
            return find(b if isinstance(b, dict) else b[0])
        return None

    hit = find(et)
    if hit is None:
        raise EvidenceLayoutError("appraisal package: no split whose left branch carries the hashevidence binding")
    raw = payload[0].get("RawEv", [])
    offset = hs[0].start + 1
    binding = base64.b64decode(raw[hs[0].start]).hex()
    return {"TYPE": "RESPONSE", "ACTION": "RUN", "SUCCESS": True, "PAYLOAD": [{"RawEv": raw[offset:]}, hit[1]]}, binding


def interpret(bundle: Bundle, summarizer: Summarizer) -> List[Component]:
    """The CVM's verdicts, one per appraised event. Refusals fail closed."""
    if bundle.meta.role != "appraisal":
        raise LedgerError(f"interpret: bundle role is {bundle.meta.role}")
    try:
        branch, _binding = appraisal_branch(bundle.payload, bundle.session)
    except EvidenceLayoutError as e:
        raise LedgerError(f"appraisal package not interpretable: {e}") from e
    return summarizer.summarize(branch, bundle.session)


# ── the acts ─────────────────────────────────────────────────────────────────


def run_appraisal(client: CvmClient, ledger: Ledger, bid: str, against: Optional[str] = None) -> Bundle:
    """Judge stored measurement `bid` on the CVM, under the manifest and
    session its own run was sent, against the reference's slots."""
    rec = ledger.get(bid)
    if rec.role != "measurement":
        raise LedgerError(f"{bid} is an {rec.role} bundle; only measurements are appraised")
    key, ref = reference(ledger, rec.protocol_id, against)
    if ref.bid == bid:
        raise LedgerError(f"{bid} is its own reference: a package's values are never its expectation")
    goldens = goldens_of(ledger, ref)
    _rec, payload, session = fetch_package(ledger, bid)
    manifest = ledger.blobs.request_input(rec, "manifest")
    if not isinstance(manifest, dict):
        raise LedgerError(f"the manifest of bundle {bid} is not in this ledger's blob store")
    plc = session.get("Session_Plc", "P0")
    request = {"TYPE": "REQUEST", "ACTION": "RUN", "REQ_PLC": plc, "TO_PLC": plc, "TERM": appraisal_term(),
               "EVIDENCE": [payload[0], inject_goldens(payload[1], goldens)], "ATTESTATION_SESSION": session}
    response = client.run(manifest, request)
    bundle = Bundle.of_run(rec.protocol_id, manifest, request, response, role="appraisal", judged=bid, against=key)
    bundle.payload  # a failed run is refused here, before anything is written
    return bundle


def appraisal_record(bundle: Bundle, components: List[Component], ledger: Ledger, config: LedgerConfig,
                     summarizer: Summarizer) -> BundleRecord:
    """The record of an appraisal bundle: the package, its verdict, what it
    judged and what it judged against. The judged bundle and the reference
    must be in the ledger, the request's evidence must be the judged package,
    and the package's evidence type must be what the term yields from it."""
    meta = bundle.meta
    if meta.role != "appraisal":
        raise LedgerError(f"appraisal_record: bundle role is {meta.role}")
    judged = ledger.get(meta.judged)
    if judged.role != "measurement":
        raise LedgerError(f"{meta.judged} is not a measurement bundle")
    if not ledger.exists(meta.against):
        raise LedgerError(f"reference {meta.against} is not in the ledger")
    evidence = bundle.request["EVIDENCE"]
    try:
        ev_desc = describe_package(evidence, bundle.session)
        desc = describe_package(bundle.payload, bundle.session, nonce_targid=APPRAISER_NONCE_TARGID)
        _branch, binding = appraisal_branch(bundle.payload, bundle.session)
    except EvidenceLayoutError as e:
        raise LedgerError(f"appraisal package not describable: {e}") from e
    if ev_desc.bid != meta.judged:
        raise LedgerError(f"the request's evidence is bundle {ev_desc.bid}, not the judged {meta.judged}")
    if desc.bid is None:
        raise LedgerError("appraisal package carries no appraiser nonce")
    if binding != judged.rawev_sha256:
        raise LedgerError(f"the hashevidence binding {binding[:16]}… is not the judged bundle's rawev hash")
    check_evidence_type(bundle.payload, bundle.request["TERM"], evidence, bundle.session, summarizer)
    comp_json = canonical_json([c.model_dump(mode="json") for c in components])
    verdict = Verdict(passed=overall(components), components_total=len(components),
                      failing=[FailingComponent(targ_id=c.targ_id, appr_asp=c.appr_asp, reason=c.reason)
                               for c in components if not c.passed],
                      components_blob=ledger.blobs.put(comp_json, "json"))
    return BundleRecord(
        bid=desc.bid, role="appraisal", protocol_id=meta.protocol_id,
        response_sha256=desc.response_sha256, blob=archive_response(bundle.response, ledger.blobs),
        rawev_count=desc.rawev_count, rawev_sha256=desc.rawev_sha256,
        nonce=NonceInfo(asp=desc.nonce.asp, b64=desc.nonce_b64), signature=desc.signature,
        inputs=[InputRef(bid=meta.judged, binding_hash=binding)], verdict=verdict,
        golden_provenance=[GoldenProvenance(source="blessing" if meta.against.startswith("blessing/") else "bundle",
                                            ref=meta.against, targets=goldens_used(evidence[1]))],
        request=request_files(bundle.request, bundle.manifest, ledger.blobs), **record_env(config))


def publish_appraisal(bundle: Bundle, ledger: Ledger, config: LedgerConfig, summarizer: Summarizer
                      ) -> Tuple[BundleRecord, List[Component]]:
    components = interpret(bundle, summarizer)
    rec = appraisal_record(bundle, components, ledger, config, summarizer)
    ledger.commit_bundles([rec])
    return rec, components


def appraise(client: CvmClient, ledger: Ledger, config: LedgerConfig, summarizer: Summarizer, bid: str,
             against: Optional[str] = None) -> Tuple[BundleRecord, List[Component]]:
    """`appraise <bid>`: run, interpret, record."""
    return publish_appraisal(run_appraisal(client, ledger, bid, against), ledger, config, summarizer)


def attest(client: CvmClient, ledger: Ledger, config: LedgerConfig, summarizer: Summarizer, protocol: ProtocolDir,
           against: Optional[str] = None) -> Tuple[BundleRecord, BundleRecord, List[Component]]:
    """`attest`: measure, publish, appraise. The measurement stands in the
    ledger even when its appraisal cannot be run."""
    measurement = publish_measurement(run_measurement(client, protocol, summarizer), ledger, config, summarizer)
    appraisal, components = appraise(client, ledger, config, summarizer, measurement.bid, against)
    return measurement, appraisal, components
