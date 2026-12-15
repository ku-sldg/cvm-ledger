"""Shared test helpers: a bare protocol dir from a legacy fixture, and a
synthetic CVM that returns packages laid out under the ledger session."""

import base64
import copy
import hashlib
import json
import secrets
import shutil
from pathlib import Path

from cvm_ledger.copland import bare_term
from cvm_ledger.cvm import CvmClient
from cvm_ledger.ledger import slot_layout
from cvm_ledger.runs import term_constructors
from cvm_ledger.summarizer import Component, Summarizer, component_id, decode_verdict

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
                raw.append(verdict_bytes(sp))
            else:
                raw.append(measured_value(slot_key(sp), drift))
    return [{"RawEv": [base64.b64encode(b).decode() for b in raw]}, et], nonce


def verdict_bytes(sp):
    """A synthetic appraiser: golden_b64 must equal the value the judged
    event measured ("" = pass); nonce_appr and sig_appr always pass."""
    if sp.asp in ("nonce_appr", "sig_appr"):
        return b""
    golden = sp.args.get("golden_b64")
    if golden is None:
        return b"no golden"
    judged = sp.args.get("_judged_asp", "")
    key = component_id(judged, sp.args) or judged
    return b"" if base64.b64decode(golden) == measured_value(key, sp.args.get("_drift", ())) else b"mismatch"


def appraise_et(et, comps, drift=()):
    """What APPR gives for `et`, shaped as the CVM shapes it: each event's
    companion (REPLACE, over the original event) beside the appraisal of
    what it extended."""
    c, body = et.get("EvidenceT_CONSTRUCTOR"), et.get("EvidenceT_BODY")
    if c == "asp_evt":
        plc, params, sub = body
        asp_id = params["ASP_ID"]
        args = {**(params.get("ASP_ARGS") or {}), "_judged_asp": asp_id, "_drift": list(drift)}
        comp = {"EvidenceT_CONSTRUCTOR": "asp_evt",
                "EvidenceT_BODY": [plc, {"ASP_ID": comps[asp_id], "ASP_ARGS": args}, copy.deepcopy(et)]}
        if sub.get("EvidenceT_CONSTRUCTOR") == "mt_evt":
            return comp
        return {"EvidenceT_CONSTRUCTOR": "split_evt", "EvidenceT_BODY": [comp, appraise_et(sub, comps, drift)]}
    if c == "split_evt":
        return {"EvidenceT_CONSTRUCTOR": "split_evt", "EvidenceT_BODY": [appraise_et(body[0], comps, drift), appraise_et(body[1], comps, drift)]}
    return copy.deepcopy(et)


class FakeSummarizer(Summarizer):
    """A plain walker over the APPR branch, one Component per companion slot
    in layout order: what the verified tool does with a theorem, for tests."""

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
    """A synthetic CVM: measurement runs give a package of deterministic
    values (`drift` names the keys that changed since the reference);
    appraisal runs judge the request's evidence as the real one does."""

    def __init__(self, targets, signed=True, prov=True, drift=(), fixed_nonce=None):
        self.targets, self.signed, self.prov, self.drift = targets, signed, prov, set(drift)
        self.fixed_nonce = fixed_nonce  # a broken nonce source: every measurement draws this
        self.requests = []
        self.nonces = []

    def run(self, manifest, request):
        self.requests.append((manifest, request))
        session = request["ATTESTATION_SESSION"]
        if "APPR" in term_constructors(request["TERM"]):
            return self._appraise(request, session)
        et = synth_package(self.targets, self.signed, self.prov)
        payload, nonce = fill_rawev(et, session, nonce=self.fixed_nonce, drift=self.drift)
        self.nonces.append(nonce)
        return {"TYPE": "RESPONSE", "ACTION": "RUN", "SUCCESS": True, "PAYLOAD": payload}

    def _appraise(self, request, session):
        judged_raw, judged_et = request["EVIDENCE"]
        comps = session["Session_Context"]["ASP_Comps"]
        hev = _evt("hashevidence", {}, judged_et)
        split = {"EvidenceT_CONSTRUCTOR": "split_evt", "EvidenceT_BODY": [hev, appraise_et(judged_et, comps, self.drift)]}
        nonce_evt = _evt("prov:asp", {"asp": "generate_nonce"}, _evt("generate_nonce", {"asp_targid": "appraiser_nonce_targ", "bytes": 32}, split))
        et = nonce_evt
        for which in reversed(("manifest", "session", "term", "evidence")):
            et = _evt("prov:input", {"input": which}, et)
        et = _evt("sig", {}, _evt("prov:self", {}, _evt("prov:version", {}, et)))
        binding = hashlib.sha256(b"".join(base64.b64decode(x) for x in judged_raw["RawEv"])).digest()
        payload, nonce = fill_rawev(et, session, drift=self.drift, binding=binding)
        self.nonces.append(nonce)
        return {"TYPE": "RESPONSE", "ACTION": "RUN", "SUCCESS": True, "PAYLOAD": payload}
