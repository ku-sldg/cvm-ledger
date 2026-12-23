"""
Conformance (docs/artifact_ontology.md §6): is a protocol an instance of the
specification's template for its chain, with the arguments the instance file
gives?

The CVM records what it ran: a bundle carries, under its signature, digests of
its term, session and manifest, and the ledger archives the documents. This
module reads those documents. It does not run anything, and nothing here is
judged by the CVM: `conforms` is this tool's statement, recorded beside the
CVM's verdicts.

Which instance file: the one a code-generation run recorded. For that run,
its own; for any other bundle, the reference run's.
"""

from __future__ import annotations

import base64
from typing import List, Literal, Optional, Tuple

from pydantic import BaseModel

from . import runs
from .common import EvidenceLayoutError, LedgerError, canonical_json
from .copland import iter_aspc_bodies
from .cvm import ProtocolDir
from .ledger import BundleRecord, Ledger, describe_package
from .plan import Plan, Step, plan
from .runs import fetch_package
from .spec import Instance, SpecError, Specification

INSTANCE = "Instance"  # the target under which a run records the project's instance file
MAX_DIFFERENCES = 12


class Conformance(BaseModel):
    """`conforms`: the protocol is the template's instance for this project.
    `differs`: it is not, and `differences` says where. `unchecked`: there is
    nothing to check it against yet."""

    status: Literal["conforms", "differs", "unchecked"]
    differences: List[str] = []
    instance_from: Optional[str] = None  # the key of the bundle whose recorded instance file was used


def steps_of(term: dict, asp_args: Optional[dict] = None) -> List[Step]:
    """The measurements and runs of a term, in order. A term that ran has its
    arguments inside it; a protocol directory's are beside it."""
    out = []
    for body in iter_aspc_bodies(term):
        asp, args = str(body.get("ASP_ID", "")), dict(body.get("ASP_ARGS") or {})
        target = args.pop("asp_targid", None) or body.get("ASP_TARG_ID", "")
        if asp_args is not None and not args:
            args = dict((asp_args.get(asp) or {}).get(target) or {})
            args.pop("asp_targid", None)
        out.append(Step(asp=asp, target=str(target), args=args))
    return out


def step_differences(want: List[Step], got: List[Step]) -> List[str]:
    out: List[str] = []
    w, g = {s.target: s for s in want}, {s.target: s for s in got}
    out += [f"{t}: the template measures it, and the protocol does not" for t in w if t not in g]
    out += [f"{t}: the protocol measures it, and the template does not" for t in g if t not in w]
    for t in w:
        if t not in g:
            continue
        if w[t].asp != g[t].asp:
            out.append(f"{t}: measured under {g[t].asp}, where the template has {w[t].asp}")
        elif w[t].args != g[t].args:
            keys = sorted(k for k in set(w[t].args) | set(g[t].args) if w[t].args.get(k) != g[t].args.get(k))
            out.append(f"{t}: argument {', '.join(keys)} is not what the instance file gives")
    if not out and [s.target for s in want] != [s.target for s in got]:
        out.append("the targets are not in the template's order")
    return out


def expected_documents(p: Plan) -> Tuple[dict, dict, dict]:
    """(term, session, manifest) as the ledger sends them for a plan."""
    args: dict = {}
    for s in p.steps:
        args.setdefault(s.asp, {})[s.target] = {**s.args, "asp_targid": s.target}
    from .plan import term_of
    lp = runs.ledger_protocol(ProtocolDir(protocol_id=p.chain, path="", term=term_of(p.steps), session=p.session,
                                         manifest=p.manifest, asp_args=args))
    return runs.measurement_term(lp), lp.session, lp.manifest


def differences(spec: Specification, inst: Instance, chain: str, term: dict, session: dict, manifest: dict) -> List[str]:
    """Where the documents of a run of `chain` depart from the template; [] when they conform."""
    try:
        p = plan(spec, inst, chain)
    except SpecError as e:
        return [f"{chain} has no template for this project: {e}"]
    want_term, want_session, want_manifest = expected_documents(p)
    out = step_differences(p.steps, steps_of(term))
    if not out and canonical_json(term) != canonical_json(want_term):
        out.append("the term is not one chain of the template's steps under the ledger's wrapper")
    if canonical_json(session) != canonical_json(want_session):
        out.append("the session's types or companions are not the template's")
    if canonical_json(manifest) != canonical_json(want_manifest):
        out.append("the manifest is not the template's")
    return out


def check_directory(spec: Specification, inst: Instance, protocol: ProtocolDir) -> List[str]:
    """A protocol directory against the template, before anything runs."""
    lp = runs.ledger_protocol(protocol)
    return differences(spec, inst, protocol.protocol_id, runs.measurement_term(lp), lp.session, lp.manifest)


def _slot(ledger: Ledger, bid: str, target: str) -> Optional[str]:
    try:
        _rec, payload, session = fetch_package(ledger, bid)
        return describe_package(payload, session).slots_by_target(payload[0]["RawEv"]).get(target)
    except (LedgerError, EvidenceLayoutError):
        return None


def instance_for(ledger: Ledger, spec: Specification, rec: BundleRecord, source: Optional[str] = None
                 ) -> Tuple[Optional[Instance], Optional[str]]:
    """The instance file a run is checked against, and the key of the bundle
    that recorded it: `source` when given; else, for a run of the command
    that writes the instance file, the one that run recorded; else the
    reference run's. A judgment that measures the instance file is still
    checked against the reference's copy, not its own."""
    if source is None:
        try:
            chain = spec.chain_of(INSTANCE)
        except SpecError:
            return None, None
        if chain == rec.protocol_id:
            source = f"bundle/{rec.bid}"
        else:
            head = ledger.head_blessing(chain) if chain else None
            if head is None:
                return None, None
            source = f"blessing/{head.bundle_bid}"
    b64 = _slot(ledger, source.split("/", 1)[1], INSTANCE)
    if b64 is None:
        return None, None
    return Instance(base64.b64decode(b64).decode()), source


def check_bundle(ledger: Ledger, rec: BundleRecord, source: Optional[str] = None) -> Optional[Conformance]:
    """The conformance of a stored measurement, from its archive; None for one taken without a specification."""
    text = ledger.blobs.specification_text(rec)
    if text is None:
        return None
    spec = Specification.from_archive(text)
    try:
        inst, used = instance_for(ledger, spec, rec, source)
    except SpecError as e:
        return Conformance(status="differs", differences=[f"the recorded instance file does not read: {e}"])
    if inst is None:
        return Conformance(status="unchecked", differences=["no code-generation run has recorded an instance file to check against"])
    docs = [ledger.blobs.request_input(rec, w) for w in ("term", "session", "manifest")]
    if any(d is None for d in docs):
        raise LedgerError(f"the documents of bundle {rec.bid} are not in this ledger's blob store")
    diffs = differences(spec, inst, rec.protocol_id, *docs)
    return Conformance(status="conforms" if not diffs else "differs", differences=diffs[:MAX_DIFFERENCES], instance_from=used)
