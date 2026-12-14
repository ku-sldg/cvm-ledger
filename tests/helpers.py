"""Shared test helpers: a bare protocol dir from a legacy fixture, and a
synthetic CVM that returns packages laid out under the ledger session."""

import base64
import json
import secrets
import shutil
from pathlib import Path

from cvm_ledger.copland import bare_term
from cvm_ledger.cvm import CvmClient
from cvm_ledger.ledger import slot_layout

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


def fill_rawev(et, session, nonce=None):
    nonce = nonce or secrets.token_bytes(32)
    raw = []
    for sp in slot_layout(et, session):
        for i in range(sp.count):
            if sp.asp == "generate_nonce":
                raw.append(nonce)
            elif sp.asp == "prov:version":
                raw.append(b"0.6.0-test")
            else:
                raw.append((sp.asp + ":" + (sp.asp_targid or sp.args.get("asp", "") or sp.args.get("input", "")) + f":{i}").encode())
    return [{"RawEv": [base64.b64encode(b).decode() for b in raw]}, et], nonce


class SynthClient(CvmClient):
    """Returns a synthetic package for every run; records the requests."""

    def __init__(self, targets, signed=True, prov=True):
        self.targets, self.signed, self.prov = targets, signed, prov
        self.requests = []
        self.nonces = []

    def run(self, manifest, request):
        self.requests.append((manifest, request))
        et = synth_package(self.targets, self.signed, self.prov)
        payload, nonce = fill_rawev(et, request["ATTESTATION_SESSION"])
        self.nonces.append(nonce)
        return {"TYPE": "RESPONSE", "ACTION": "RUN", "SUCCESS": True, "PAYLOAD": payload}
