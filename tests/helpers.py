"""Shared test helpers: protocol dirs for tests, and a synthetic CVM whose
packages are a function of the term it is sent, so the fake type checker
(`expected_et`) is its oracle exactly as the verified one is the CVM's."""

import base64
import copy
import hashlib
import json
import secrets
import shutil
from pathlib import Path

from cvm_ledger.copland import bare_term, iter_aspc_bodies
from cvm_ledger.cvm import CvmClient
from cvm_ledger.ledger import slot_layout
from cvm_ledger.runs import term_constructors
from cvm_ledger.summarizer import Component, Summarizer, SummaryError, component_id, decode_verdict

FIXTURES = Path(__file__).parent / "fixtures"


def bare_protocol_dir(src: Path, dst: Path) -> Path:
    """Copy a pybb-era fixture (term with SIG/APPR, goldens in asp_args) as a
    protocol dir of this tool: bare term, no golden_b64."""
    shutil.copytree(src, dst)
    term = json.loads((dst / "term.json").read_text())
    (dst / "term.json").write_text(json.dumps(bare_term(term), indent=1))
    args = json.loads((dst / "asp_args.json").read_text())
    for targets in args.values():
        for a in targets.values():
            a.pop("golden_b64", None)
            a.pop("golden_ts", None)
    (dst / "asp_args.json").write_text(json.dumps(args, indent=1))
    return dst


def synth_protocol_dir(dst: Path, targets, src: Path = FIXTURES / "temp_control_aadl_slang_l1a", seq: str = "bseq") -> Path:
    """A protocol dir measuring `targets` [(asp_id, targ_id, args)]: a
    both_paths chain of ASPs (or, `seq="lseq"`, an ill-typed sequence of
    them), under the l1a session and manifest."""
    dst.mkdir(parents=True)
    for name in ("session.json", "manifest.json"):
        shutil.copy(src / name, dst / name)
    nodes = [{"TERM_CONSTRUCTOR": "asp", "TERM_BODY": {"ASP_CONSTRUCTOR": "ASPC", "ASP_BODY": {"ASP_ID": a, "ASP_TARG_ID": t}}}
             for a, t, _ in targets]
    term = nodes[-1]
    for node in reversed(nodes[:-1]):
        term = {"TERM_CONSTRUCTOR": seq, "TERM_BODY": ["both_paths", node, term] if seq == "bseq" else [node, term]}
    args = {}
    for a, t, extra in targets:
        args.setdefault(a, {})[t] = {**extra, "asp_targid": t}
    (dst / "term.json").write_text(json.dumps(term, indent=1))
    (dst / "asp_args.json").write_text(json.dumps(args, indent=1))
    return dst


def term_targets(term):
    """(asp_id, targ_id, args) per measuring ASP of a wrapped term, in order."""
    out = []
    for body in iter_aspc_bodies(term):
        asp_id = body.get("ASP_ID", "")
        if asp_id in ("generate_nonce", "hashevidence") or asp_id.startswith("prov:"):
            continue
        args = dict(body.get("ASP_ARGS") or {})
        out.append((asp_id, args.pop("asp_targid", None), args))
    return out


def expected_et(term, evidence_et, session, signed=True, prov=True):
    """The evidence type the synthetic CVM gives `term` over `evidence_et`."""
    if "APPR" in term_constructors(term):
        comps = session["Session_Context"]["ASP_Comps"]
        hev = _evt("hashevidence", {}, evidence_et)
        judged = {"EvidenceT_CONSTRUCTOR": "split_evt", "EvidenceT_BODY": [hev, appraise_et(evidence_et, comps)]}
        block = _evt("prov:asp", {"asp": "generate_nonce"}, _evt("generate_nonce", {"asp_targid": "appraiser_nonce_targ", "bytes": 32}))
        for which in reversed(("manifest", "session", "term", "evidence")):
            block = _evt("prov:input", {"input": which}, block)
        block = _evt("prov:self", {}, _evt("prov:version", {}, block))
        return _evt("sig", {}, {"EvidenceT_CONSTRUCTOR": "split_evt", "EvidenceT_BODY": [block, judged]})
    return synth_package(term_targets(term), signed, prov)


def relabel_target(et, old, new):
    """A dishonest site's edit: one target id in the EvidenceT, the RawEv untouched."""
    if not isinstance(et, dict):
        return
    if et.get("EvidenceT_CONSTRUCTOR") == "asp_evt":
        params = et["EvidenceT_BODY"][1]
        if (params.get("ASP_ARGS") or {}).get("asp_targid") == old:
            params["ASP_ARGS"]["asp_targid"] = new
        relabel_target(et["EvidenceT_BODY"][2], old, new)
    elif et.get("EvidenceT_CONSTRUCTOR") == "split_evt":
        for x in et["EvidenceT_BODY"]:
            relabel_target(x, old, new)


def _evt(asp_id, args=None, sub=None):
    return {"EvidenceT_CONSTRUCTOR": "asp_evt",
            "EvidenceT_BODY": ["P0", {"ASP_ID": asp_id, "ASP_ARGS": args or {}}, sub or {"EvidenceT_CONSTRUCTOR": "mt_evt"}]}


def synth_package(targets, signed=True, prov=True, nonce=None):
    """What the CVM would hand back for the wrapped term, structurally: the
    executor's prov slots, then `(meas a) < a` per ASP, under `sig`. RawEv
    is filled per slot from the layout, so the package always describes."""
    measured = {"EvidenceT_CONSTRUCTOR": "mt_evt"}
    for asp_id, targ, args in reversed(targets):
        node = _evt(asp_id, {"asp_targid": targ, **args}, measured)
        measured = _evt("prov:asp", {"asp": asp_id}, node) if prov else node
    nonce_evt = _evt("generate_nonce", {"asp_targid": "nonce_targ", "bytes": 32})
    if prov:
        nonce_evt = _evt("prov:asp", {"asp": "generate_nonce"}, nonce_evt)
    et = {"EvidenceT_CONSTRUCTOR": "split_evt", "EvidenceT_BODY": [nonce_evt, measured]}
    if prov:
        for which in reversed(("manifest", "session", "term", "evidence")):
            et = _evt("prov:input", {"input": which}, et)
        et = _evt("prov:self", {}, _evt("prov:version", {}, et))
    if signed:
        et = _evt("sig", {}, et)
    return et


def slot_key(sp):
    """What a slot measures: the prov slot name or the target id, else the ASP id."""
    return component_id(sp.asp, sp.args) or sp.asp


def measured_value(key, drift=()):
    """The bytes a synthetic ASP reports for `key`; drifted keys report a second version."""
    if key == "version":
        return b"0.6.0-test"
    return (key + (":v2" if key in drift else ":v1")).encode()


def fill_rawev(et, session, nonce=None, drift=(), binding=None):
    nonce = nonce or secrets.token_bytes(32)
    raw = []
    for sp in slot_layout(et, session):
        for i in range(sp.count):
            if sp.asp == "generate_nonce":
                raw.append(nonce)
            elif sp.asp == "hashevidence":
                raw.append(binding or b"no-binding")
            elif sp.companion:
                raw.append(verdict_bytes(sp, drift))
            else:
                raw.append(measured_value(slot_key(sp), drift))
    return [{"RawEv": [base64.b64encode(b).decode() for b in raw]}, et], nonce


def verdict_bytes(sp, drift=()):
    """A synthetic appraiser: golden_b64 must equal the value the judged
    event measured ("" = pass); nonce_appr and sig_appr always pass."""
    if sp.asp in ("nonce_appr", "sig_appr"):
        return b""
    golden = sp.args.get("golden_b64")
    if golden is None:
        return b"no golden"
    judged = sp.args.get("_judged_asp", "")
    key = component_id(judged, sp.args) or judged
    return b"" if base64.b64decode(golden) == measured_value(key, drift) else b"mismatch"


def appraise_et(et, comps):
    """What APPR gives for `et`, shaped as the CVM shapes it: each event's
    companion (REPLACE, over the original event) beside the appraisal of
    what it extended."""
    c, body = et.get("EvidenceT_CONSTRUCTOR"), et.get("EvidenceT_BODY")
    if c == "asp_evt":
        plc, params, sub = body
        asp_id = params["ASP_ID"]
        args = {**(params.get("ASP_ARGS") or {}), "_judged_asp": asp_id}
        comp = {"EvidenceT_CONSTRUCTOR": "asp_evt",
                "EvidenceT_BODY": [plc, {"ASP_ID": comps[asp_id], "ASP_ARGS": args}, copy.deepcopy(et)]}
        if sub.get("EvidenceT_CONSTRUCTOR") == "mt_evt":
            return comp
        return {"EvidenceT_CONSTRUCTOR": "split_evt", "EvidenceT_BODY": [comp, appraise_et(sub, comps)]}
    if c == "split_evt":
        return {"EvidenceT_CONSTRUCTOR": "split_evt", "EvidenceT_BODY": [appraise_et(body[0], comps), appraise_et(body[1], comps)]}
    return copy.deepcopy(et)


def _innone_over_evidence(term, session, empty=True):
    """Does some EXTEND/InNone ASP of `term` receive non-empty evidence? The
    one rule of typeof that eval lacks, over the shapes the tests use."""
    types = session["Session_Context"]["ASP_Types"]
    c, body = term["TERM_CONSTRUCTOR"], term["TERM_BODY"]
    if c == "asp":
        if body["ASP_CONSTRUCTOR"] != "ASPC":
            return False
        t = types.get(body["ASP_BODY"]["ASP_ID"], {}).get("FWD", {})
        return not empty and t.get("FWD") == "EXTEND" and t.get("EvInSig") == "NONE"
    if c == "prov":
        return _innone_over_evidence(body, session, empty)
    if c == "lseq":
        return _innone_over_evidence(body[0], session, empty) or _innone_over_evidence(body[1], session, False)
    if c == "bseq":
        sp, l, r = body
        return (_innone_over_evidence(l, session, empty and sp in ("left_path", "both_paths") or sp in ("right_path", "no_path"))
                or _innone_over_evidence(r, session, empty and sp in ("right_path", "both_paths") or sp in ("left_path", "no_path")))
    return False


class FakeSummarizer(Summarizer):
    """A plain walker over the APPR branch, one Component per companion slot
    in layout order, and the synthetic CVM's evidence type as a function of
    the term: what the verified tool does with a theorem, for tests."""

    def evidence_type(self, term, evidence, session):
        if _innone_over_evidence(term, session):
            raise SummaryError("typecheck failed: Type checking failed")  # tc_extend_in_none
        return expected_et(term, evidence[1], session)

    def summarize(self, response, session):
        payload = response["PAYLOAD"]
        raw = payload[0]["RawEv"]
        out = []
        for sp in slot_layout(payload[1], session):
            if not sp.companion:
                continue
            judged = sp.args.get("_judged_asp", "")
            passed, reason = decode_verdict(raw[sp.start])
            out.append(Component(appr_asp=sp.asp, target_asp=judged, targ_id=component_id(judged, sp.args),
                                 passed=passed, reason=reason, args=sp.args))
        return out


class SynthClient(CvmClient):
    """A synthetic CVM: the package's shape is `expected_et` of the term it is
    sent (`signed`/`prov` False give an ill-typed one); its values are
    deterministic, `drift` naming the keys that changed since the reference;
    appraisal runs judge the request's evidence as the real one does."""

    def __init__(self, targets=None, signed=True, prov=True, drift=(), fixed_nonce=None):
        self.signed, self.prov, self.drift = signed, prov, set(drift)
        self.fixed_nonce = fixed_nonce  # a broken nonce source: every measurement draws this
        self.requests = []
        self.nonces = []

    def run(self, manifest, request):
        self.requests.append((manifest, request))
        session = request["ATTESTATION_SESSION"]
        judged_raw, judged_et = request["EVIDENCE"]
        et = expected_et(request["TERM"], judged_et, session, self.signed, self.prov)
        binding = None
        if "APPR" in term_constructors(request["TERM"]):
            binding = hashlib.sha256(b"".join(base64.b64decode(x) for x in judged_raw["RawEv"])).digest()
        payload, nonce = fill_rawev(et, session, nonce=None if binding else self.fixed_nonce, drift=self.drift, binding=binding)
        self.nonces.append(nonce)
        return {"TYPE": "RESPONSE", "ACTION": "RUN", "SUCCESS": True, "PAYLOAD": payload}
