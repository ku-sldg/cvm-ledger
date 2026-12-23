"""Shared test helpers: protocol dirs for tests, and a synthetic CVM whose
packages are a function of the term it is sent, so the fake type checker
(`expected_et`) is its oracle exactly as the verified one is the CVM's."""

import base64
import copy
import hashlib
import json
import shutil
from pathlib import Path

from cvm_ledger.common import CHECK_NONCE_ASP, MEASUREMENT_NONCE_ID, NONCE_EVT, nonce_targid
from cvm_ledger.copland import bare_term, iter_aspc_bodies, nonce_evt
from cvm_ledger.cvm import CvmClient
from cvm_ledger.ledger import rawev_bytes, slot_layout
from cvm_ledger.common import canonical_json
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
        if asp_id == "hashevidence" or asp_id.startswith("prov:"):
            continue
        args = dict(body.get("ASP_ARGS") or {})
        out.append((asp_id, args.pop("asp_targid", None), args))
    return out


def expected_et(term, evidence_et, session, signed=True, prov=True):
    """The evidence type the synthetic CVM gives `term` over `evidence_et`:
    the ledger's two shapes, `sig (split <nonce> (prov M))` and
    `sig (split (prov (hashevidence e)) (appr e))` for `e = split (nonce_evt 2) judged`."""
    if "APPR" in term_constructors(term):
        hev = _evt("hashevidence", {}, evidence_et)
        if prov:
            hev = _prov_stack(_evt("prov:asp", {"asp": "hashevidence"}, hev))
        return _evt("sig", {}, _split(hev, appraise_et(evidence_et, session["Session_Context"])))
    return synth_package(term_targets(term), signed, prov, evidence_et)


def _prov_stack(measured):
    """The executor's prov slots over `measured`, in the CVM's slot order."""
    for which in reversed(("manifest", "session", "term", "evidence")):
        measured = _evt("prov:input", {"input": which}, measured)
    return _evt("prov:self", {}, _evt("prov:version", {}, measured))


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


def _split(l, r):
    return {"EvidenceT_CONSTRUCTOR": "split_evt", "EvidenceT_BODY": [l, r]}


def synth_package(targets, signed=True, prov=True, input_et=None):
    """What the CVM would hand back for the wrapped term, structurally: the
    input nonce copied on the left; on the right the executor's prov slots,
    then `(meas a) < a` per ASP; under `sig`. RawEv is filled per slot from
    the layout, so the package always describes."""
    measured = {"EvidenceT_CONSTRUCTOR": "mt_evt"}
    for asp_id, targ, args in reversed(targets):
        node = _evt(asp_id, {"asp_targid": targ, **args}, measured)
        measured = _evt("prov:asp", {"asp": asp_id}, node) if prov else node
    if prov:
        measured = _prov_stack(measured)
    et = _split(input_et or nonce_evt(MEASUREMENT_NONCE_ID), measured)
    if signed:
        et = _evt("sig", {}, et)
    return et


def slot_key(sp):
    """What a slot measures: the prov slot name or the target id, else the ASP id."""
    return component_id(sp.asp, sp.args) or sp.asp


def read_key(sp, key):
    """Whose bytes a slot holds: a view is read as the file it is cut from."""
    return sp.args.get("view_of") or key


REGION = b"|region:"


def region_of(data):
    """The synthetic region of a file's bytes: what follows the marker, else its first version."""
    return data.split(REGION, 1)[1] if REGION in data else b"v1"


def read_value(sp, key, drift=()):
    """The bytes a slot reads. A file has one region, apart from the rest of
    it: `region:<file>` in `drift` changes the region wherever that file is
    read, and a view's own id in `drift` changes it as that view reads it."""
    parent = read_key(sp, key)
    value = measured_value(parent, drift)
    return value + REGION + b"v2" if f"region:{parent}" in drift or (parent != key and key in drift) else value


class FakeCutter:
    """The region cutter over synthetic bytes: one region R with one clause, `case C1`."""

    def cut(self, rule, data):
        return [] if data == bytes(32) else [{"name": "R", "clauses": [["case C1", [region_of(data).decode()]]]}]

    def diff(self, rule, current, reference):
        if region_of(current) == region_of(reference):
            return []
        return [{"region": "R", "status": "differs", "clauses": {"case C1": "differs"}, "outside_clause": False}]


def fake_digest(doc):
    """The synthetic CVM's prov:input value for a request document, and the fake tool's digest of it."""
    return hashlib.sha256(canonical_json(doc)).digest()


def measured_value(key, drift=()):
    """The bytes a synthetic ASP reports for `key`; drifted keys report a second version."""
    if key == "version":
        return b"0.6.0-test"
    return (key + (":v2" if key in drift else ":v1")).encode()


def input_nonces(evidence, session):
    """{nonce id: bytes} of a request's input evidence: what the CVM copies or retains."""
    raw = rawev_bytes(evidence)
    return {sp.nonce_id: raw[sp.start] for sp in slot_layout(evidence[1], session) if sp.asp == NONCE_EVT}


def fill_rawev(et, session, nonces, drift=(), binding=None, inputs=None, judged_inputs=None):
    """RawEv per slot of `et`: nonces by id, the binding, verdicts, this run's
    input digests (`inputs`), measured values. Companions over the judged
    run's input slots compare against `judged_inputs`, its slot bytes."""
    raw = []
    for sp in slot_layout(et, session):
        for i in range(sp.count):
            key = slot_key(sp)
            if sp.asp == NONCE_EVT:
                raw.append(nonces[sp.nonce_id])
            elif sp.asp == "hashevidence":
                raw.append(binding or b"no-binding")
            elif sp.companion:
                raw.append(verdict_bytes(sp, drift, nonces, judged_inputs))
            elif key in (inputs or {}):
                raw.append(inputs[key])
            else:
                raw.append(read_value(sp, key, drift))
    return [{"RawEv": [base64.b64encode(b).decode() for b in raw]}, et]


def verdict_bytes(sp, drift=(), nonces=None, judged_inputs=None):
    """A synthetic appraiser: golden_b64 must equal the value the judged
    event measured ("" = pass); check_nonce compares its golden to the nonce
    it judged; sig_appr always passes."""
    if sp.asp in ("sig_appr", "magic_appr"):
        return b""
    golden = sp.args.get("golden_b64")
    if sp.asp.endswith("_region_appr"):  # a region companion: only the region of the two copies is compared
        if not golden or base64.b64decode(golden) == bytes(32):
            return b'{"mismatch": "no-reference-region", "kind": "synthetic"}'
        diffs = FakeCutter().diff(None, read_value(sp, sp.args.get("asp_targid"), drift), base64.b64decode(golden))
        return json.dumps({"mismatch": "regions", "kind": "synthetic", "regions": diffs}).encode() if diffs else b""
    if str(sp.args.get("asp_targid", "")).endswith(".result"):  # a live appraiser: the tool's exit, whatever the golden
        return b"exit 1" if sp.args["asp_targid"] in drift else b""
    if sp.asp == CHECK_NONCE_ASP:
        return b"" if golden and base64.b64decode(golden) == (nonces or {}).get(sp.args["_nonce_id"]) else b"nonce does not match the golden challenge"
    if golden is None:
        return b"no golden"
    judged = sp.args.get("_judged_asp", "")
    key = component_id(judged, sp.args) or judged
    actual = (judged_inputs or {}).get(key) or read_value(sp, key, drift)
    return b"" if base64.b64decode(golden) == actual else b"mismatch"


def appraise_et(et, ctx):
    """What APPR gives for `et`, shaped as the CVM shapes it: each event's
    companion (REPLACE, over the original event) beside the appraisal of
    what it extended; `check_nonce` (EXTEND) over a nonce, with the
    session's `Nonce_Args` for its id."""
    comps = ctx["ASP_Comps"]
    c, body = et.get("EvidenceT_CONSTRUCTOR"), et.get("EvidenceT_BODY")
    if c == "nonce_evt":
        args = {**(ctx.get("Nonce_Args") or {}).get(str(body), {}), "_judged_asp": "nonce_creation", "_nonce_id": body}
        return _evt(CHECK_NONCE_ASP, args, copy.deepcopy(et))
    if c == "asp_evt":
        plc, params, sub = body
        asp_id = params["ASP_ID"]
        args = {**(params.get("ASP_ARGS") or {}), "_judged_asp": asp_id}
        comp = {"EvidenceT_CONSTRUCTOR": "asp_evt",
                "EvidenceT_BODY": [plc, {"ASP_ID": comps[asp_id], "ASP_ARGS": args}, copy.deepcopy(et)]}
        if sub.get("EvidenceT_CONSTRUCTOR") == "mt_evt":
            return comp
        return _split(comp, appraise_et(sub, ctx))
    if c == "split_evt":
        return _split(appraise_et(body[0], ctx), appraise_et(body[1], ctx))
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
    in layout order; the synthetic CVM's evidence type as a function of the
    term; the first nonce slot of the layout as the package's key: what the
    verified tool does with theorems, for tests."""

    def evidence_type(self, term, evidence, session):
        if _innone_over_evidence(term, session):
            raise SummaryError("typecheck failed: Type checking failed")  # tc_extend_in_none
        return expected_et(term, evidence[1], session)

    def nonce_slot(self, payload, session):
        for sp in slot_layout(payload[1], session):
            if sp.asp == NONCE_EVT:
                return sp.nonce_id, base64.b64decode(payload[0]["RawEv"][sp.start])
        raise SummaryError("nonce_slot refused the evidence: no nonce slot")

    def prov_digests(self, manifest, session, term, evidence):
        return {k: base64.b64encode(fake_digest(d)).decode()
                for k, d in (("manifest", manifest), ("session", session), ("term", term), ("evidence", evidence))}

    def summarize(self, response, session):
        payload = response["PAYLOAD"]
        raw = payload[0]["RawEv"]
        out = []
        for sp in slot_layout(payload[1], session):
            if not sp.companion:
                continue
            judged = sp.args.get("_judged_asp", "")
            passed, reason = decode_verdict(raw[sp.start])
            if sp.asp == CHECK_NONCE_ASP:
                out.append(Component(appr_asp=sp.asp, target_asp=judged, targ_id=nonce_targid(sp.args["_nonce_id"]),
                                     passed=passed, reason=reason))
                continue
            out.append(Component(appr_asp=sp.asp, target_asp=judged, targ_id=component_id(judged, sp.args),
                                 passed=passed, reason=reason, args=sp.args))
        return out


class SynthClient(CvmClient):
    """A synthetic CVM: the package's shape is `expected_et` of the term it is
    sent (`signed`/`prov` False give an ill-typed one); its values are
    deterministic, `drift` naming the keys that changed since the reference;
    the input nonces are copied or retained as the real one does, and
    appraisal runs judge the request's evidence."""

    def __init__(self, targets=None, signed=True, prov=True, drift=(), files=None):
        self.signed, self.prov, self.drift = signed, prov, set(drift)
        self.files = dict(files or {})  # {target or prov slot: bytes}: what is read there, in place of the synthetic value
        self.requests = []

    def run(self, manifest, request):
        self.requests.append((manifest, request))
        session = request["ATTESTATION_SESSION"]
        evidence = request["EVIDENCE"]
        et = expected_et(request["TERM"], evidence[1], session, self.signed, self.prov)
        inputs = {f"input:{k}": fake_digest(d) for k, d in (("manifest", manifest), ("session", session), ("term", request["TERM"]), ("evidence", evidence))}
        inputs.update({k: v for k, v in self.files.items() if k not in self.drift})
        binding, judged_inputs = None, None
        if "APPR" in term_constructors(request["TERM"]):
            binding = hashlib.sha256(b"".join(rawev_bytes(evidence))).digest()
            judged_et, judged_raw = evidence[1]["EvidenceT_BODY"][1], rawev_bytes(evidence)[1:]
            judged_inputs = {slot_key(sp): judged_raw[sp.start] for sp in slot_layout(judged_et, session) if sp.asp == "prov:input"}
            judged_inputs.update({k: v for k, v in self.files.items() if k not in self.drift})
        payload = fill_rawev(et, session, input_nonces(evidence, session), drift=self.drift, binding=binding,
                             inputs=inputs, judged_inputs=judged_inputs)
        return {"TYPE": "RESPONSE", "ACTION": "RUN", "SUCCESS": True, "PAYLOAD": payload}
