"""
Audit of an appraisal from the ledger alone (docs/artifact_ontology.md §9):
for each target, the bytes that were judged, the bytes they were judged
against, and the chain behind those: which bundle, which blessing, by whom.
For a view, the region and each clause of it on both sides.

Nothing here runs the CVM or reads the working tree. The judged bytes are a
slot of the judged bundle. The reference bytes are the golden inside the
appraisal's own archived request, which the appraisal's signature covers,
and the audit checks that it is the slot of the reference the record names.
Regions are cut by `region_cut`, the cutter the companions are built from
(asp-libs, region_appr), so an audit shows what was compared.

For a view of a blessed file, the audit also answers what no appraisal
does: did the code-generation run that the same appraisal relies on read
this same region? That is the link between "the woven code is the
promote's" and "the contract is the blessed one".
"""

from __future__ import annotations

import base64
import functools
import json
import os
import subprocess
import tempfile
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional

from pydantic import BaseModel

from .appraise import goldens_of, injected_goldens, is_configuration, measured_args, specification_of
from .common import LedgerError, sha256_hex
from .ledger import BundleRecord, Ledger
from .runs import fetch_package
from .spec import Specification

OUTSIDE = ""  # the cutter's key for the lines of a region that belong to no named clause


class Cutter(ABC):
    """Cuts a file into regions and clauses, as the region companions do."""

    @abstractmethod
    def cut(self, rule: List[str], data: bytes) -> List[dict]:
        """[{name, clauses: [[clause, [lines]], …]}] of `data` under `rule` (the cut mode and its arguments)."""

    @abstractmethod
    def diff(self, rule: List[str], current: bytes, reference: bytes) -> List[dict]:
        """[{region, status, clauses: {clause: how}, outside_clause}]: where `current` departs from `reference`."""


class RegionCut(Cutter):
    """`region_cut` of asp-libs: the same code the companions judge with."""

    def __init__(self, binary: str):
        self.binary = binary

    def _run(self, rule: List[str], files: List[bytes], against: bool) -> Any:
        if not (os.path.isfile(self.binary) and os.access(self.binary, os.X_OK)):
            raise LedgerError(f"the region cutter is not at {self.binary} (build asp-libs' region_appr)")
        paths = []
        try:
            for data in files:
                fd, path = tempfile.mkstemp(prefix="cvm-ledger-cut-")
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                paths.append(path)
            cmd = [self.binary, rule[0], paths[0], *rule[1:], *(["--against", paths[1]] if against else [])]
            done = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        finally:
            for path in paths:
                os.unlink(path)
        if done.returncode not in (0, 1) or not done.stdout.strip():
            raise LedgerError(f"region_cut failed: {done.stderr.strip()[:200]}")
        return json.loads(done.stdout)

    def cut(self, rule: List[str], data: bytes) -> List[dict]:
        return self._run(rule, [data], against=False)

    def diff(self, rule: List[str], current: bytes, reference: bytes) -> List[dict]:
        return self._run(rule, [current, reference], against=True)


class Side(BaseModel):
    """One copy of a target's bytes: where it is in the ledger."""

    bundle: str  # bundle/<bid>
    slot: str
    sha256: str
    size: int


class Reference(Side):
    source: str  # blessing | bundle
    chain: Optional[str] = None
    blessed_by: str = ""  # the committer fingerprint on the blessing
    blessed_at: str = ""
    note: str = ""
    rests_on: List[str] = []
    in_request: bool = False  # the golden the appraisal's request carries is this slot


class RegionAudit(BaseModel):
    rule: str
    of: str  # the file the view is cut from
    arguments: Dict[str, str] = {}
    clauses: Dict[str, str] = {}  # clause -> equal | differs | missing | added
    regions: Dict[str, str] = {}  # region -> equal | differs | missing | added
    outside_clause: List[str] = []  # regions with a difference in no named clause
    reference_has_region: bool = True


class Translated(BaseModel):
    """Whether the code-generation run this appraisal relies on read the same region of the same file."""

    promote: str  # blessing/<bid> of the reference run
    chain: str
    same: bool
    clauses: Dict[str, str] = {}  # the clauses that differ, if any
    read_by_promote: bool = True  # False: that run did not measure the file at all


class TargetAudit(BaseModel):
    target: str
    cls: str = ""
    verdict: str  # passed | refused | recorded | live | no reference
    reason: str = ""
    judged: Optional[Side] = None
    reference: Optional[Reference] = None
    equal: Optional[bool] = None  # the whole bytes, judged against reference
    paths: Dict[str, str] = {}  # a file set: path -> differs | missing | added
    region: Optional[RegionAudit] = None
    translated: List[Translated] = []
    consistent: bool = True  # what the audit finds agrees with what the record says
    notes: List[str] = []

    @property
    def holds(self) -> bool:
        return self.consistent and self.verdict in ("passed", "recorded", "live") and all(t.same for t in self.translated)


class Audit(BaseModel):
    appraisal: str
    judged: str
    chain: str
    reading: Dict[str, Any] = {}
    targets: List[TargetAudit] = []

    @property
    def holds(self) -> bool:
        return all(t.holds for t in self.targets)


def _side(bid: str, slot: str, data: bytes) -> dict:
    return {"bundle": f"bundle/{bid}", "slot": slot, "sha256": sha256_hex(data), "size": len(data)}


@functools.lru_cache(maxsize=64)
def _slots(ledger: Ledger, bid: str) -> Dict[str, str]:
    return goldens_of(ledger, ledger.get(bid))  # a stored bundle does not change


def cut_rule(spec: Specification, target: str, args: dict) -> Optional[List[str]]:
    """`region_cut`'s mode and arguments for a view target, from its region rule and its measurement's arguments."""
    kind, _name = spec.parse(target)
    if not kind.view:
        return None
    rule = spec.regions[kind.region]
    if "cut" not in rule:
        raise LedgerError(f"region rule {kind.region} names no `cut` mode for the region cutter")
    return [str(rule["cut"]), *[str(args.get(a, "")) for a in (rule.get("args") or {})]]


def _statuses(reference: List[dict], diffs: List[dict]) -> RegionAudit:
    """Every region and clause of the reference, and what the current copy adds, with how each stands."""
    out = RegionAudit(rule="", of="", reference_has_region=bool(reference))
    by_region = {d["region"]: d for d in diffs}
    for r in reference:
        d = by_region.get(r["name"])
        out.regions[r["name"]] = d["status"] if d else "equal"
        for clause, _lines in r["clauses"]:
            if clause != OUTSIDE:
                out.clauses[clause] = "missing" if d and d["status"] == "missing" else (d or {}).get("clauses", {}).get(clause, "equal")
        if d and d.get("outside_clause"):
            out.outside_clause.append(r["name"])
    for d in diffs:
        out.regions.setdefault(d["region"], d["status"])
        for clause, how in d.get("clauses", {}).items():
            out.clauses.setdefault(clause, how)
    return out


def audit(ledger: Ledger, appraisal_bid: str, cutter: Cutter, targets: Optional[List[str]] = None) -> Audit:
    """The audit of every judged target of an appraisal, or of `targets`."""
    a = ledger.get(appraisal_bid)
    if a.role != "appraisal":
        raise LedgerError(f"{appraisal_bid} is a {a.role} bundle; an audit starts from an appraisal")
    judged_rec, payload, _session = fetch_package(ledger, a.inputs[0].bid)
    spec = specification_of(ledger, judged_rec)
    if spec is None:
        raise LedgerError(f"{judged_rec.bid} was measured without a specification: there are no chains to walk")
    judged = _slots(ledger, judged_rec.bid)
    measured = measured_args(payload[1])
    evidence = ledger.blobs.request_input(a, "evidence")
    blob = ledger.blobs.get(a.verdict.components_blob) if a.verdict.components_blob else None
    if evidence is None or blob is None:
        raise LedgerError(f"the request or the components of appraisal {appraisal_bid} are not in this ledger's blob store")
    in_request = injected_goldens(evidence[1])
    components = {c["targ_id"]: c for c in json.loads(blob) if c.get("targ_id")}
    classes = {f.targ_id: f.cls for f in a.verdict.failing}
    by_target = {t: g for g in a.golden_provenance for t in g.targets}
    promotes = {g.chain: g.ref for g in a.golden_provenance if g.ref and (g.chain or "").startswith("promote/")}
    v = a.verdict
    out = Audit(appraisal=f"bundle/{a.bid}", judged=f"bundle/{judged_rec.bid}", chain=judged_rec.protocol_id,
                reading={"passed": v.passed, "result": v.result, "anchored": v.anchored, "stack": v.stack, "protocol": v.protocol})
    wanted = targets or [t for t in by_target if not is_configuration(t)]
    for target in wanted:
        if target not in by_target:
            raise LedgerError(f"{target} is not a target of {judged_rec.protocol_id}")
        out.targets.append(_target(ledger, spec, cutter, target, by_target[target], components.get(target) or {}, classes.get(target, ""),
                                   judged_rec, judged, measured.get(target) or {}, in_request, promotes))
    return out


def _target(ledger: Ledger, spec: Specification, cutter: Cutter, target: str, prov: Any, comp: dict, cls: str,
            judged_rec: BundleRecord, judged: Dict[str, str], args: dict, in_request: Dict[str, str], promotes: Dict[str, str]) -> TargetAudit:
    passed = bool(comp.get("passed"))
    t = TargetAudit(target=target, cls=cls, verdict="passed" if passed else "refused", reason="" if passed else str(comp.get("reason", "")))
    if target in judged:
        data = base64.b64decode(judged[target])
        t.judged = Side(**_side(judged_rec.bid, target, data))
    if prov.source in ("live", "recorded"):
        t.verdict = prov.source
        return t
    if prov.source == "missing":
        t.verdict = "no reference"
        t.notes.append(f"{prov.chain or 'its chain'} has no reference; the appraisal judged it against a value that cannot match")
        return t
    if prov.source == "request":
        t.notes.append("judged against the run's own archived request")
        return t
    # a reference bundle: its slot, the blessing that made it the reference, and the golden the appraisal carried
    ref_bid = prov.ref.split("/", 1)[1]
    if is_configuration(target):
        slot = "version" if target == "version" else spec.stack_target(target)
    else:
        _chain, slot = spec.view_reference(target, args.get("view_of"))
    ref_b64 = _slots(ledger, ref_bid).get(slot)
    if ref_b64 is None or t.judged is None:
        t.consistent = False
        t.notes.append(f"the reference {prov.ref} has no slot {slot}" if ref_b64 is None else "the judged bundle has no such slot")
        return t
    ref = base64.b64decode(ref_b64)
    cur = base64.b64decode(judged[target])
    blessing = ledger.blessing_of(ref_bid)
    t.reference = Reference(**_side(ref_bid, slot, ref), source=prov.source, chain=prov.chain,
                            blessed_by=blessing.committer_fp if blessing else "", blessed_at=blessing.created_at if blessing else "",
                            note=blessing.note if blessing else "", rests_on=list(blessing.rests_on) if blessing else [],
                            in_request=in_request.get(target) == ref_b64)
    if not t.reference.in_request:
        t.consistent = False
        t.notes.append("the golden in the appraisal's request is not the reference's slot")
    t.equal = cur == ref
    rule = cut_rule(spec, target, args) if not is_configuration(target) else None
    if rule is None:
        t.paths = _paths(cur, ref)
        if t.equal != passed:
            t.consistent = False
            t.notes.append(f"the record says {t.verdict}, and the bytes are {'equal' if t.equal else 'different'}")
        return t
    kind, _name = spec.parse(target)
    t.region = _statuses(cutter.cut(rule, ref), cutter.diff(rule, cur, ref))
    t.region.rule, t.region.of = kind.region, args.get("view_of", "")
    t.region.arguments = {a: str(args.get(a, "")) for a in (spec.regions[kind.region].get("args") or {})}
    same = t.region.reference_has_region and all(s == "equal" for s in t.region.regions.values())
    if same != passed:
        t.consistent = False
        t.notes.append(f"the record says {t.verdict}, and cutting the two copies again finds them {'equal' if same else 'different'}")
    # a view of a blessed file: did each code-generation run this appraisal relies on read this same region?
    if kind.established != "generated":
        parent = args.get("view_of", "")
        for chain, pref in sorted(promotes.items()):
            p_b64 = _slots(ledger, pref.split("/", 1)[1]).get(parent)
            if p_b64 is None:
                t.translated.append(Translated(promote=pref, chain=chain, same=False, read_by_promote=False))
                continue
            d = _statuses(cutter.cut(rule, ref), cutter.diff(rule, base64.b64decode(p_b64), ref))
            differing = {c: how for c, how in d.clauses.items() if how != "equal"}
            t.translated.append(Translated(promote=pref, chain=chain, clauses=differing,
                                           same=d.reference_has_region and all(s == "equal" for s in d.regions.values())))
    return t


def _paths(cur: bytes, ref: bytes) -> Dict[str, str]:
    """For a file set, measured as a {path: hash} map: the paths that differ."""
    try:
        c, r = json.loads(cur), json.loads(ref)
    except ValueError:
        return {}
    if not (isinstance(c, dict) and isinstance(r, dict)):
        return {}
    out = {p: "differs" for p in c if p in r and c[p] != r[p]}
    out.update({p: "missing" for p in r if p not in c})
    out.update({p: "added" for p in c if p not in r})
    return dict(sorted(out.items()))


def clause_text(ledger: Ledger, cutter: Cutter, side: Side, rule: List[str], clause: str) -> Optional[List[str]]:
    """The lines of one clause in one stored copy, or None when that copy has no such clause."""
    b64 = _slots(ledger, side.bundle.split("/", 1)[1]).get(side.slot)
    if b64 is None:
        return None
    for region in cutter.cut(rule, base64.b64decode(b64)):
        for name, lines in region["clauses"]:
            if name == clause:
                return lines
    return None


def extract(ledger: Ledger, side: Side) -> bytes:
    """The bytes of one stored copy."""
    b64 = _slots(ledger, side.bundle.split("/", 1)[1]).get(side.slot)
    if b64 is None:
        raise LedgerError(f"{side.bundle} has no slot {side.slot}")
    return base64.b64decode(b64)
