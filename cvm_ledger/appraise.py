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

Where a golden comes from. A measurement taken under a specification
(docs/artifact_ontology.md) is judged against several chains: each target
against the reference of the chain its artifact names, `bless/<artifact>` or
`promote/<tool>.<command>`, and the CVM's and ASPs' own digests against the
blessed primitives of the stack. A chain with no reference leaves its targets
a golden that cannot match. What is declared recorded, and what a promote
itself writes, is measured under a recording id and judged against nothing.
The digests of the run's own documents only tie the archive to the run:
whether that protocol was an approved one is the conformance tool's
statement (conformance.py), recorded beside the CVM's verdicts. Without a
specification there is one reference, the protocol's own head, for everything.
"""

from __future__ import annotations

import base64
import copy
import json
from typing import Any, Dict, Iterable, List, Optional, Tuple, Union

from .bundle_dir import Bundle
from . import runs
from .common import (APPRAISAL_NONCE_ID, CHECK_NONCE_ASP, MEASUREMENT_NONCE_ID, RECORDING_APPR, SIG_ASPS, EvidenceLayoutError,
                     LedgerError, canonical_json, nonce_targid, sha256_hex)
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
    is_prov_asp,
    rawev_bytes,
    slot_layout,
)
from .conformance import check_bundle as conformance_of
from .spec import Specification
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

MISSING_GOLDEN_B64 = base64.b64encode(bytes(32)).decode()  # a target with no reference: no companion matches it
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
    et = {"EvidenceT_CONSTRUCTOR": "split_evt",
          "EvidenceT_BODY": [nonce_evt(APPRAISAL_NONCE_ID), inject_goldens(judged_payload[1], goldens)]}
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


# ── the references and their goldens ─────────────────────────────────────────

OWN = ""  # an `--against` value that names no chain: the judged protocol's own
Against = Union[None, str, Iterable[str], Dict[str, str]]


def parse_against(against: Against) -> Dict[str, str]:
    """`--against` values as {chain: ref}: `<chain>=<ref>`, or a bare ref for the protocol's own chain."""
    if against is None:
        return {}
    if isinstance(against, dict):
        return dict(against)
    out: Dict[str, str] = {}
    for a in ([against] if isinstance(against, str) else against):
        chain, sep, ref = a.partition("=")
        chain, ref = (chain, ref) if sep else (OWN, a)
        if chain in out or not ref:
            raise LedgerError(f"--against {a}: one reference per chain, as <chain>=<bid> or a bare <bid>")
        out[chain] = ref
    return out


def reference(ledger: Ledger, protocol_id: str, against: Optional[str] = None) -> Tuple[str, BundleRecord]:
    """(key, record) of the measurement bundle whose slots are the goldens of
    chain `protocol_id`: `against` as a `blessing/<bid>` key or a measurement
    bid, else the chain's latest blessing. Refuses a bundle of another chain."""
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


def head_reference(ledger: Ledger, chain: str, override: Optional[str] = None) -> Optional[Tuple[str, BundleRecord]]:
    """`reference`, or None for a chain with no head when none is named."""
    if override is None and ledger.head_blessing(chain) is None:
        return None
    return reference(ledger, chain, override)


def goldens_of(ledger: Ledger, ref: BundleRecord) -> Dict[str, str]:
    """Base64 slot per target id and per prov slot name of the reference's package."""
    _rec, payload, session = fetch_package(ledger, ref.bid)
    return describe_package(payload, session).slots_by_target(payload[0]["RawEv"])


PER_RUN_INPUT = "input:evidence"  # digested from the judged run's own archived request, not the reference's
REFERENCE_INPUTS = ("manifest", "session", "term")


def input_goldens(ledger: Ledger, ref: Optional[BundleRecord], judged: BundleRecord, summarizer: Summarizer) -> Dict[str, str]:
    """The `input:*` goldens: the verified tool's canonical digests of the
    reference's archived manifest, session and term, and of the judged run's
    archived request evidence (design.md §15). The CVM judges the slots.
    With no reference, only the judged run's own evidence digest."""
    docs = {}
    for which, rec in (*((w, ref or judged) for w in REFERENCE_INPUTS), ("evidence", judged)):
        doc = ledger.blobs.request_input(rec, which)
        if doc is None:
            raise LedgerError(f"the {which} of bundle {rec.bid} is not in this ledger's blob store")
        docs[which] = doc
    try:
        d = summarizer.prov_digests(docs["manifest"], docs["session"], docs["term"], docs["evidence"])
    except SummaryError as e:
        raise LedgerError(f"input goldens: {e}") from e
    return {f"input:{which}": d[which] for which in ((*REFERENCE_INPUTS, "evidence") if ref is not None else ("evidence",))}


def specification_of(ledger: Ledger, rec: BundleRecord) -> Optional[Specification]:
    """The specification a measurement was taken under, from its archive; None for one taken without."""
    if rec.specification is None:
        return None
    text = ledger.blobs.specification_text(rec)
    if text is None:
        raise LedgerError(f"the specification of bundle {rec.bid} is not in this ledger's blob store")
    return Specification.from_archive(text)


def is_configuration(name: str) -> bool:
    """A prov slot name: the run's own configuration, judged against the protocol's own chain."""
    return name in ("self", "version") or name.startswith(("input:", "asp:"))


def _source(key: str) -> str:
    return "blessing" if key.startswith("blessing/") else "bundle"


def resolve_goldens(ledger: Ledger, rec: BundleRecord, payload: list, summarizer: Summarizer,
                    against: Against = None) -> Tuple[Dict[str, str], List[GoldenProvenance]]:
    """{name: golden_b64} for the judged events of measurement `rec`, and
    where each came from, one entry per reference."""
    over, own = parse_against(against), rec.protocol_id
    keys = goldens_used(inject_goldens(payload[1], {}))
    spec = specification_of(ledger, rec)
    request = lambda names: GoldenProvenance(source="request", ref=f"bundle/{rec.bid}", targets=[k for k in keys if k in names])  # noqa: E731

    def own_reference_refused(ref: BundleRecord) -> None:
        if ref.bid == rec.bid:
            raise LedgerError(f"{rec.bid} is its own reference: a package's values are never its expectation")

    if spec is None:
        if set(over) - {OWN}:
            raise LedgerError("--against <chain>=<ref> applies to a measurement taken under a specification")
        key, ref = reference(ledger, own, over.get(OWN))
        own_reference_refused(ref)
        goldens = {**goldens_of(ledger, ref), **input_goldens(ledger, ref, rec, summarizer)}
        return goldens, [GoldenProvenance(source=_source(key), ref=key, targets=[k for k in keys if k != PER_RUN_INPUT]),
                         request([PER_RUN_INPUT])]

    refs: Dict[str, Optional[Tuple[str, BundleRecord]]] = {}
    slots: Dict[str, Dict[str, str]] = {}

    def consult(chain: str) -> Dict[str, str]:
        if chain not in refs:
            refs[chain] = head_reference(ledger, chain, over.get(chain, over.get(OWN) if chain == own else None))
            slots[chain] = {}
            if refs[chain] is not None:
                own_reference_refused(refs[chain][1])
                slots[chain] = goldens_of(ledger, refs[chain][1])
        return slots[chain]

    # the run's own documents: these goldens tie the archive to the run, and judge nothing about the protocol
    goldens: Dict[str, str] = dict(input_goldens(ledger, rec, rec, summarizer))
    measured = measured_args(payload[1])
    used: Dict[str, List[str]] = {}
    missing: Dict[Optional[str], List[str]] = {}
    live: List[str] = []
    recorded: List[str] = []
    for k in keys:
        if k in goldens:
            continue
        if is_configuration(k):  # the CVM's and an ASP's own digest: against the blessed primitive
            primitive = spec.stack_target(k)
            chain = f"bless/{primitive}" if primitive else None
            value = consult(chain).get("version" if k == "version" else primitive) if chain else None
        elif spec.is_result(k):
            live.append(k)
            continue
        elif spec.recorded_in(own, k):
            recorded.append(k)
            continue
        else:  # a view's golden is the file it is cut from: the companion cuts both
            chain, slot = spec.view_reference(k, (measured.get(k) or {}).get("view_of"))
            value = consult(chain).get(slot)
        if value is None:
            missing.setdefault(chain, []).append(k)
        else:
            goldens[k] = value
            used.setdefault(chain, []).append(k)
    unread = sorted(c or "(own chain)" for c in over if (own if c == OWN else c) not in refs)
    if unread:
        raise LedgerError(f"--against names {', '.join(unread)}, which no target of this bundle is judged against")
    provenance = [GoldenProvenance(source=_source(refs[c][0]), ref=refs[c][0], chain=c, targets=used[c]) for c in sorted(used)]
    provenance += [GoldenProvenance(source="missing", chain=c, targets=missing[c]) for c in sorted(missing, key=str)]
    if live:
        provenance.append(GoldenProvenance(source="live", targets=live))
    if recorded:
        provenance.append(GoldenProvenance(source="recorded", chain=own, targets=recorded))
    return goldens, provenance + [request(set(goldens) - {t for g in provenance for t in g.targets})]


def configuration_reference(provenance: List[GoldenProvenance]) -> Optional[str]:
    """The bid of the bundle whose archived documents gave the `input:*` goldens, or None."""
    for g in provenance:
        if g.ref and g.source != "request" and "input:term" in g.targets:
            return g.ref.split("/", 1)[1]
    return None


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


def measured_args(et: Any) -> Dict[str, dict]:
    """{target: its measurement's ASP args} of the events of `et`."""
    out: Dict[str, dict] = {}

    def walk(n: Any) -> None:
        if not isinstance(n, dict):
            return
        c, b = n.get("EvidenceT_CONSTRUCTOR"), n.get("EvidenceT_BODY")
        if c == "asp_evt":
            args = b[1].get("ASP_ARGS") or {}
            if args.get("asp_targid"):
                out.setdefault(args["asp_targid"], args)
            walk(b[2])
        elif c == "split_evt":
            walk(b[0]); walk(b[1])
        elif c in ("left_evt", "right_evt"):
            walk(b if isinstance(b, dict) else b[0])

    walk(et)
    return out


def check_input_goldens(evidence: list, ledger: Ledger, ref: Optional[BundleRecord], judged: BundleRecord, summarizer: Summarizer) -> None:
    """An archived appraisal request must carry the `input:*` goldens the
    reference's and judged bundle's documents give; with no reference, ones
    that cannot match. Shared by merging."""
    want = {f"input:{w}": MISSING_GOLDEN_B64 for w in REFERENCE_INPUTS} if ref is None else {}
    want.update(input_goldens(ledger, ref, judged, summarizer))
    got = injected_goldens(evidence[1])
    for key, value in want.items():
        if key in got and got[key] != value:
            raise LedgerError(f"the appraisal request's {key} golden is not the digest of the archived document")


def inject_goldens(et: Any, goldens: Dict[str, str]) -> Any:
    """`golden_b64` into every judged event's args of the evidence type. A
    target no reference supplies gets a value that cannot match: a new file, a
    new binary, an unknown input, a chain with no head, fails closed. Nonce
    slots carry no args: their goldens travel in the session's `Nonce_Args`."""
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


def in_sync(ledger: Ledger, chain: str) -> List[Tuple[str, str, Optional[str], bool]]:
    """Whether the reference run of promote `chain` read the currently
    blessed inputs: per input, (target, its chain, that chain's head bid or
    None, slots equal). A comparison of stored packages; no CVM run, since a
    reference cannot be appraised against itself. This is `CodegenInSync`."""
    head = ledger.head_blessing(chain)
    if head is None:
        raise LedgerError(f"{chain} has no reference run")
    rec = ledger.get(head.bundle_bid)
    spec = specification_of(ledger, rec)
    if spec is None:
        raise LedgerError(f"the reference run of {chain} was taken without a specification")
    out = []
    for target, value in sorted(goldens_of(ledger, rec).items()):
        if is_configuration(target) or spec.is_result(target) or spec.recorded_in(chain, target):
            continue
        its_chain = spec.chain_of(target)
        ref = head_reference(ledger, its_chain)
        out.append((target, its_chain, ref[1].bid if ref else None,
                    ref is not None and goldens_of(ledger, ref[1]).get(target) == value))
    return out


# ── reading the verdicts under a specification ───────────────────────────────

INTEGRITY, RESULT, ANCHORING, STACK, RECORDED = "integrity", "result", "anchoring", "stack", "recorded"
ACCEPTED_ON = (INTEGRITY, RESULT, ANCHORING)  # what a run is accepted on; `passed` is every class and a conforming protocol
ADVANCES_ON = (INTEGRITY, RESULT)  # what a promote becomes the reference on, with conformance: its commands exited cleanly


def component_class(c: Component, spec: Specification, own: str) -> str:
    """integrity: the nonces, the signature, the digests of the run's own
    documents. result: a command's exit, judged live. anchoring: a target
    against the reference of its chain. stack: the CVM's and the ASPs'
    digests against the blessed primitives. recorded: what is measured under
    the always-pass companion because the specification says so."""
    if c.appr_asp == CHECK_NONCE_ASP or c.target_asp in SIG_ASPS or not c.targ_id:
        return INTEGRITY
    if is_prov_asp(c.target_asp):
        return INTEGRITY if c.targ_id.startswith("input:") else STACK
    if spec.is_result(c.targ_id):
        return RESULT
    return RECORDED if c.appr_asp == RECORDING_APPR and spec.recorded_in(own, c.targ_id) else ANCHORING


def held(c: Component, k: str) -> bool:
    """Passed, and judged: a result or an anchoring under the always-pass companion was never looked at."""
    return c.passed and not (k in (RESULT, ANCHORING) and c.appr_asp == RECORDING_APPR)


def reading(components: List[Component], classes: List[str], provenance: List[GoldenProvenance]) -> Dict[str, Any]:
    """What the components say, class by class. `stack` is `blessed` when
    every digest matched its primitive, `unblessed` when the ones that did
    not have no blessed primitive to match, `changed` otherwise."""
    of = lambda k: [c for c, kk in zip(components, classes) if kk == k]  # noqa: E731
    ok = lambda k: all(held(c, k) for c in of(k))  # noqa: E731
    no_reference = {t for g in provenance if g.source == "missing" for t in g.targets}
    stack = "blessed" if ok(STACK) else "unblessed" if all(c.targ_id in no_reference for c in of(STACK) if not c.passed) else "changed"
    return {"components_held": bool(components) and all(held(c, k) for c, k in zip(components, classes)),
            "result": "none" if not of(RESULT) else ("clean" if ok(RESULT) else "failed"),
            "anchored": ok(ANCHORING), "stack": stack}


def classify(ledger: Ledger, judged_bid: str, components: List[Component]) -> Optional[List[str]]:
    """The class of each component, or None for a measurement taken without a specification."""
    judged = ledger.get(judged_bid)
    spec = specification_of(ledger, judged)
    return None if spec is None else [component_class(c, spec, judged.protocol_id) for c in components]


def accepted(components: List[Component], classes: Optional[List[str]] = None, strict: bool = False,
             on: Tuple[str, ...] = ACCEPTED_ON, conforms: bool = True) -> bool:
    """What a caller acts on. Without a specification, every component. With
    one: the classes of `on`, by default integrity, results and anchoring;
    `strict`, every class and a conforming protocol, which is the verdict's
    `passed`."""
    if classes is None:
        return overall(components)
    return bool(components) and all(held(c, k) for c, k in zip(components, classes) if strict or k in on) and (conforms or not strict)


# ── the acts ─────────────────────────────────────────────────────────────────


def run_appraisal(client: CvmClient, ledger: Ledger, bid: str, summarizer: Summarizer, against: Against = None) -> Bundle:
    """Judge stored measurement `bid` on the CVM, under the manifest and
    session its own run was sent, against the slots of its references and the
    digests of its own chain's documents."""
    rec = ledger.get(bid)
    if rec.role != "measurement":
        raise LedgerError(f"{bid} is an {rec.role} bundle; only measurements are appraised")
    _rec, payload, session = fetch_package(ledger, bid)
    goldens, provenance = resolve_goldens(ledger, rec, payload, summarizer, against)
    manifest = ledger.blobs.request_input(rec, "manifest")
    if not isinstance(manifest, dict):
        raise LedgerError(f"the manifest of bundle {bid} is not in this ledger's blob store")
    plc = session.get("Session_Plc", "P0")
    own = runs.draw_nonce()
    request = {"TYPE": "REQUEST", "ACTION": "RUN", "REQ_PLC": plc, "TO_PLC": plc, "TERM": appraisal_term(),
               "EVIDENCE": appraisal_evidence(own, payload, goldens),
               "ATTESTATION_SESSION": appraisal_session(session, bytes.fromhex(bid), own)}
    response = client.run(manifest, request)
    bundle = Bundle.of_run(rec.protocol_id, manifest, request, response, role="appraisal", judged=bid, against=provenance)
    bundle.payload  # a failed run is refused here, before anything is written
    return bundle


def appraisal_record(bundle: Bundle, components: List[Component], ledger: Ledger, config: LedgerConfig,
                     summarizer: Summarizer) -> BundleRecord:
    """The record of an appraisal bundle: the package, its verdict, what it
    judged and what it judged against. The judged bundle and every reference
    must be in the ledger, the request must be this run's nonce beside the
    judged package under the two-key `Nonce_Args`, the provenance must cover
    the goldens the request carries, and the package's evidence type must be
    what the term yields from it."""
    meta = bundle.meta
    if meta.role != "appraisal":
        raise LedgerError(f"appraisal_record: bundle role is {meta.role}")
    judged = ledger.get(meta.judged)
    if judged.role != "measurement":
        raise LedgerError(f"{meta.judged} is not a measurement bundle")
    for g in meta.against:
        if g.source == "request" and g.ref != f"bundle/{judged.bid}":
            raise LedgerError("an appraisal's request goldens are those of the bundle it judged")
        if g.ref and not ledger.exists(g.ref):
            raise LedgerError(f"reference {g.ref} is not in the ledger")
    evidence = bundle.request["EVIDENCE"]
    if {t for g in meta.against for t in g.targets} != set(goldens_used(evidence[1])):
        raise LedgerError("the bundle's golden provenance does not cover the goldens its request carries")
    desc = describe(bundle, summarizer)
    try:
        _branch, binding = appraisal_branch(bundle.payload, bundle.session)
    except EvidenceLayoutError as e:
        raise LedgerError(f"appraisal package not describable: {e}") from e
    check_appraisal_inputs(evidence, bundle.session, judged, bytes.fromhex(desc.bid), binding)
    spec = specification_of(ledger, judged)
    classes = [component_class(c, spec, judged.protocol_id) for c in components] if spec is not None else [""] * len(components)
    read = {"passed": overall(components)}
    if spec is not None:
        conf = conformance_of(ledger, judged)
        r = reading(components, classes, meta.against)
        read = {"passed": r["components_held"] and conf.status == "conforms", "result": r["result"], "anchored": r["anchored"],
                "stack": r["stack"], "protocol": conf.status, "protocol_differences": conf.differences,
                "protocol_instance": conf.instance_from}
    comp_json = canonical_json([c.model_dump(mode="json") for c in components])
    verdict = Verdict(**read, components_total=len(components),
                      failing=[FailingComponent(targ_id=c.targ_id, appr_asp=c.appr_asp, reason=c.reason, cls=k)
                               for c, k in zip(components, classes) if not c.passed],
                      components_blob=ledger.blobs.put(comp_json, "json"))
    return BundleRecord(
        bid=desc.bid, role="appraisal", protocol_id=meta.protocol_id,
        response_sha256=desc.response_sha256, blob=archive_response(bundle.response, ledger.blobs),
        rawev_count=desc.rawev_count, rawev_sha256=desc.rawev_sha256, signature=desc.signature,
        inputs=[InputRef(bid=meta.judged, binding_hash=binding)], verdict=verdict,
        golden_provenance=list(meta.against),
        request=request_files(bundle.request, bundle.manifest, ledger.blobs), specification=judged.specification, **record_env(config))


def publish_appraisal(bundle: Bundle, ledger: Ledger, config: LedgerConfig, summarizer: Summarizer
                      ) -> Tuple[BundleRecord, List[Component]]:
    components = interpret(bundle, summarizer)
    rec = appraisal_record(bundle, components, ledger, config, summarizer)
    ledger.commit_bundles([rec])
    return rec, components


def appraise(client: CvmClient, ledger: Ledger, config: LedgerConfig, summarizer: Summarizer, bid: str,
             against: Against = None) -> Tuple[BundleRecord, List[Component]]:
    """`appraise <bid>`: run, interpret, record."""
    return publish_appraisal(run_appraisal(client, ledger, bid, summarizer, against), ledger, config, summarizer)


def attest(client: CvmClient, ledger: Ledger, config: LedgerConfig, summarizer: Summarizer, protocol: ProtocolDir,
           against: Against = None) -> Tuple[BundleRecord, BundleRecord, List[Component]]:
    """`attest`: measure, publish, appraise. The measurement stands in the
    ledger even when its appraisal cannot be run."""
    measurement = publish_measurement(run_measurement(client, protocol, summarizer), ledger, config, summarizer)
    appraisal, components = appraise(client, ledger, config, summarizer, measurement.bid, against)
    return measurement, appraisal, components
