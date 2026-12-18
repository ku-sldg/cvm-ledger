"""
Appraisal of a stored measurement bundle against a reference, and `attest`.

    appraisal run   lseq (bseq both_paths (asp hashevidence) APPR) SIG
                    over  split (nonce_evt 2) <judged package>
                    initial evidence: this run's nonce beside the judged
                    package, every event's expectation (`golden_b64`)
                    injected from the reference's slot for the same target
                    id or prov slot name; the session's `Nonce_Args` give
                    `check_nonce` the judged bundle's key for `nonce_evt 1`
                    and this run's for `nonce_evt 2`.

The CVM judges; the verified summarizer reads its verdicts; this module
records them as one `appraisal` bundle pointing at the bundle it judged.
"""

from __future__ import annotations

import base64
import copy
import json
from typing import Any, Dict, List, Optional, Tuple

from .bundle_dir import Bundle
from . import runs
from .common import (APPRAISAL_NONCE_ID, MEASUREMENT_NONCE_ID, SIG_ASPS, EvidenceLayoutError, LedgerError, canonical_json,
                     nonce_targid, sha256_hex)
from .copland import nonce_evt
from .config import LedgerConfig
from .cvm import CvmClient, ProtocolDir
from .ledger import (
    BlessingRecord,
    BundleRecord,
    FailingComponent,
    GoldenProvenance,
    InputRef,
    Ledger,
    Verdict,
    describe_package,
    rawev_bytes,
    slot_layout,
)
from .runs import (
    APPR,
    SIG,
    archive_response,
    asp,
    bseq,
    canonical_order,
    describe,
    fetch_package,
    lseq,
    publish_measurement,
    record_env,
    request_files,
    run_measurement,
)
from .summarizer import Component, Summarizer, SummaryError, component_id, overall

MISSING_GOLDEN_B64 = base64.b64encode(bytes(32)).decode()  # a target the reference lacks: cannot match
UNJUDGED_BY_GOLDEN = SIG_ASPS  # sig_appr takes no golden; nonces are judged through Nonce_Args


def appraisal_term() -> dict:
    """`hashevidence` binds this run's nonce and the judged package in one
    digest beside their appraisal, under the signature; `prov` around it
    signs the appraiser's own inputs (session with `Nonce_Args`, goldens)."""
    return lseq(bseq("both_paths", runs.prov(asp("hashevidence", {})), APPR), SIG)


def nonce_args(judged_key: bytes, own: bytes) -> dict:
    """`Session_Context.Nonce_Args`: what `check_nonce` expects in each nonce slot."""
    return {str(MEASUREMENT_NONCE_ID): {"golden_b64": base64.b64encode(judged_key).decode(), "asp_targid": nonce_targid(MEASUREMENT_NONCE_ID)},
            str(APPRAISAL_NONCE_ID): {"golden_b64": base64.b64encode(own).decode(), "asp_targid": nonce_targid(APPRAISAL_NONCE_ID)}}


def appraisal_session(session: dict, judged_key: bytes, own: bytes) -> dict:
    s = copy.deepcopy(session)
    s.setdefault("Session_Context", {})["Nonce_Args"] = nonce_args(judged_key, own)
    return canonical_order(s)


def appraisal_evidence(own: bytes, judged_payload: list, goldens: Dict[str, str]) -> list:
    """`split (nonce_evt 2) <judged with goldens>`, the nonce in slot 0."""
    raw = [base64.b64encode(own).decode(), *judged_payload[0]["RawEv"]]
    et = {"EvidenceT_CONSTRUCTOR": "split_evt", "EvidenceT_BODY": [nonce_evt(APPRAISAL_NONCE_ID), inject_goldens(judged_payload[1], goldens)]}
    return [{"RawEv": raw}, et]


def check_appraisal_inputs(evidence: list, session: dict, judged: BundleRecord, own: bytes, binding: str) -> None:
    """What an appraisal's archived request must be, given its own key and the
    bundle it names: slot 0 is its nonce, the rest the judged bytes, the
    `hashevidence` binding their digest, and `Nonce_Args` exactly the two
    keys. Shared by publishing and merging."""
    raw = rawev_bytes(evidence)
    if not raw or raw[0] != own:
        raise LedgerError("the request's slot 0 is not the appraisal nonce")
    if sha256_hex(b"".join(raw[1:])) != judged.rawev_sha256:
        raise LedgerError(f"the request's evidence is not the bytes of the judged bundle {judged.bid[:16]}…")
    et = evidence[1]
    if not (isinstance(et, dict) and et.get("EvidenceT_CONSTRUCTOR") == "split_evt" and et["EvidenceT_BODY"][0] == nonce_evt(APPRAISAL_NONCE_ID)):
        raise LedgerError(f"the request's evidence is not split (nonce_evt {APPRAISAL_NONCE_ID}) <judged>")
    if binding != sha256_hex(b"".join(raw)):
        raise LedgerError(f"the hashevidence binding {binding[:16]}… is not the digest of the appraisal nonce and the judged bytes")
    want = nonce_args(bytes.fromhex(judged.bid), own)
    if (session.get("Session_Context") or {}).get("Nonce_Args") != want:
        raise LedgerError("the session's Nonce_Args are not {1: the judged key, 2: the appraisal key}")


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
    return describe_package(payload, session).slots_by_target(payload[0]["RawEv"])


PER_RUN_INPUT = "input:evidence"  # digested from the judged run's own archived request, not the reference's


def input_goldens(ledger: Ledger, ref: BundleRecord, judged: BundleRecord, summarizer: Summarizer) -> Dict[str, str]:
    """The `input:*` goldens: the verified tool's canonical digests of the
    reference's archived manifest, session and term, and of the judged run's
    archived request evidence (design.md §15). The CVM judges the slots."""
    docs = {}
    for which, rec in (("manifest", ref), ("session", ref), ("term", ref), ("evidence", judged)):
        doc = ledger.blobs.request_input(rec, which)
        if doc is None:
            raise LedgerError(f"the {which} of bundle {rec.bid} is not in this ledger's blob store")
        docs[which] = doc
    try:
        d = summarizer.prov_digests(docs["manifest"], docs["session"], docs["term"], docs["evidence"])
    except SummaryError as e:
        raise LedgerError(f"input goldens: {e}") from e
    return {f"input:{which}": d[which] for which in ("manifest", "session", "term", "evidence")}


def injected_goldens(et: Any) -> Dict[str, str]:
    """{target: golden_b64} of the events of `et` that carry a golden."""
    out: Dict[str, str] = {}

    def walk(n: Any) -> None:
        if not isinstance(n, dict):
            return
        c, b = n.get("EvidenceT_CONSTRUCTOR"), n.get("EvidenceT_BODY")
        if c == "asp_evt":
            params = b[1]
            args = params.get("ASP_ARGS") or {}
            if "golden_b64" in args:
                key = component_id(str(params.get("ASP_ID", "")), args)
                if key:
                    out.setdefault(key, args["golden_b64"])
            walk(b[2])
        elif c == "split_evt":
            walk(b[0]); walk(b[1])
        elif c in ("left_evt", "right_evt"):
            walk(b if isinstance(b, dict) else b[0])

    walk(et)
    return out


def check_input_goldens(evidence: list, ledger: Ledger, ref: BundleRecord, judged: BundleRecord, summarizer: Summarizer) -> None:
    """An archived appraisal request must carry the `input:*` goldens the
    reference's and judged bundle's documents give. Shared by merging."""
    want = input_goldens(ledger, ref, judged, summarizer)
    got = injected_goldens(evidence[1])
    for key, value in want.items():
        if got.get(key) != value:
            raise LedgerError(f"the appraisal request's {key} golden is not the digest of the archived document")


def inject_goldens(et: Any, goldens: Dict[str, str]) -> Any:
    """`golden_b64` into every judged event's args of the evidence type. A
    target the reference does not know gets a value that cannot match: a new
    file, a new binary, an unknown input, fails closed. Nonce slots carry no
    args: their goldens travel in the session's `Nonce_Args`."""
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
    return sorted(injected_goldens(et))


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


def run_appraisal(client: CvmClient, ledger: Ledger, bid: str, summarizer: Summarizer, against: Optional[str] = None) -> Bundle:
    """Judge stored measurement `bid` on the CVM, under the manifest and
    session its own run was sent, against the reference's slots and the
    digests of its documents."""
    rec = ledger.get(bid)
    if rec.role != "measurement":
        raise LedgerError(f"{bid} is an {rec.role} bundle; only measurements are appraised")
    key, ref = reference(ledger, rec.protocol_id, against)
    if ref.bid == bid:
        raise LedgerError(f"{bid} is its own reference: a package's values are never its expectation")
    _rec, payload, session = fetch_package(ledger, bid)
    goldens = {**goldens_of(ledger, ref), **input_goldens(ledger, ref, rec, summarizer)}
    manifest = ledger.blobs.request_input(rec, "manifest")
    if not isinstance(manifest, dict):
        raise LedgerError(f"the manifest of bundle {bid} is not in this ledger's blob store")
    plc = session.get("Session_Plc", "P0")
    own = runs.draw_nonce()
    request = {"TYPE": "REQUEST", "ACTION": "RUN", "REQ_PLC": plc, "TO_PLC": plc, "TERM": appraisal_term(),
               "EVIDENCE": appraisal_evidence(own, payload, goldens),
               "ATTESTATION_SESSION": appraisal_session(session, bytes.fromhex(bid), own)}
    response = client.run(manifest, request)
    bundle = Bundle.of_run(rec.protocol_id, manifest, request, response, role="appraisal", judged=bid, against=key)
    bundle.payload  # a failed run is refused here, before anything is written
    return bundle


def appraisal_record(bundle: Bundle, components: List[Component], ledger: Ledger, config: LedgerConfig,
                     summarizer: Summarizer) -> BundleRecord:
    """The record of an appraisal bundle: the package, its verdict, what it
    judged and what it judged against. The judged bundle and the reference
    must be in the ledger, the request must be this run's nonce beside the
    judged package under the two-key `Nonce_Args`, and the package's evidence
    type must be what the term yields from it."""
    meta = bundle.meta
    if meta.role != "appraisal":
        raise LedgerError(f"appraisal_record: bundle role is {meta.role}")
    judged = ledger.get(meta.judged)
    if judged.role != "measurement":
        raise LedgerError(f"{meta.judged} is not a measurement bundle")
    if not ledger.exists(meta.against):
        raise LedgerError(f"reference {meta.against} is not in the ledger")
    evidence = bundle.request["EVIDENCE"]
    desc = describe(bundle, summarizer)
    try:
        _branch, binding = appraisal_branch(bundle.payload, bundle.session)
    except EvidenceLayoutError as e:
        raise LedgerError(f"appraisal package not describable: {e}") from e
    check_appraisal_inputs(evidence, bundle.session, judged, bytes.fromhex(desc.bid), binding)
    comp_json = canonical_json([c.model_dump(mode="json") for c in components])
    verdict = Verdict(passed=overall(components), components_total=len(components),
                      failing=[FailingComponent(targ_id=c.targ_id, appr_asp=c.appr_asp, reason=c.reason)
                               for c in components if not c.passed],
                      components_blob=ledger.blobs.put(comp_json, "json"))
    return BundleRecord(
        bid=desc.bid, role="appraisal", protocol_id=meta.protocol_id,
        response_sha256=desc.response_sha256, blob=archive_response(bundle.response, ledger.blobs),
        rawev_count=desc.rawev_count, rawev_sha256=desc.rawev_sha256, signature=desc.signature,
        inputs=[InputRef(bid=meta.judged, binding_hash=binding)], verdict=verdict,
        golden_provenance=[GoldenProvenance(source="blessing" if meta.against.startswith("blessing/") else "bundle",
                                            ref=meta.against, targets=[t for t in goldens_used(evidence[1]) if t != PER_RUN_INPUT]),
                           GoldenProvenance(source="request", ref=f"bundle/{judged.bid}", targets=[PER_RUN_INPUT])],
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
    return publish_appraisal(run_appraisal(client, ledger, bid, summarizer, against), ledger, config, summarizer)


def attest(client: CvmClient, ledger: Ledger, config: LedgerConfig, summarizer: Summarizer, protocol: ProtocolDir,
           against: Optional[str] = None) -> Tuple[BundleRecord, BundleRecord, List[Component]]:
    """`attest`: measure, publish, appraise. The measurement stands in the
    ledger even when its appraisal cannot be run."""
    measurement = publish_measurement(run_measurement(client, protocol, summarizer), ledger, config, summarizer)
    appraisal, components = appraise(client, ledger, config, summarizer, measurement.bid, against)
    return measurement, appraisal, components
