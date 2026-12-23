"""Blessings and the provenance view of stored bundles."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Tuple

from .appraise import INTEGRITY, attest
from .common import EvidenceLayoutError, LedgerError
from .config import LedgerConfig
from .cvm import CvmClient, ProtocolDir
from .ledger import BlessingRecord, BundleRecord, Ledger, ProvView, prov_values
from .runs import fetch_package, record_env
from .summarizer import Component, Summarizer

PROMOTE = "promote/"  # the chain of a command that writes: its reference is its last clean run


def prov_view_of(ledger: Ledger, bid: str) -> Optional[ProvView]:
    """The `prov:*` values of a stored bundle, laid out under the session its
    run was sent; None when the package carries none or cannot be fetched here."""
    try:
        _rec, payload, session = fetch_package(ledger, bid)
        return prov_values(payload, session)
    except (LedgerError, EvidenceLayoutError, ValueError):
        return None


def is_promote(rec: BundleRecord) -> bool:
    return rec.specification is not None and rec.protocol_id.startswith(PROMOTE)


def clean_appraisals(ledger: Ledger, bid: str) -> List[str]:
    """The appraisals of `bid` that a promote's advance rests on: every
    command exited cleanly, the nonces and signature held, and the protocol
    that ran conforms to its template for the instance file the run recorded."""
    return [a.bid for a in ledger.appraisals_of(bid)
            if a.verdict is not None and a.verdict.result == "clean" and a.verdict.protocol == "conforms"
            and not any(f.cls == INTEGRITY for f in a.verdict.failing)]


def bless(ledger: Ledger, config: LedgerConfig, bid: str, note: str = "",
          supersedes: Optional[List[str]] = None) -> BlessingRecord:
    """Approve measurement bundle `bid` as the reference for its protocol. It
    must carry provenance, since later runs are judged against its slots. It
    supersedes the current chain head unless `supersedes` says otherwise; a
    forked chain must be named explicitly. A run of a promote becomes the
    reference when its commands exited cleanly and its protocol conforms: it
    must have an appraisal that shows both, and the blessing names it."""
    rec = ledger.get(bid)
    if rec.role != "measurement":
        raise LedgerError(f"{bid} is an {rec.role} bundle, not a measurement bundle")
    if prov_view_of(ledger, bid) is None:
        raise LedgerError(f"{bid} carries no provenance or cannot be fetched here")
    rests_on: List[str] = []
    if is_promote(rec):
        rests_on = clean_appraisals(ledger, bid)
        if not rests_on:
            raise LedgerError(f"{bid} is a run of {rec.protocol_id}: it becomes the reference only when its commands exited "
                              "cleanly and its protocol conforms, and no appraisal of it shows that (`cvm-ledger promote` runs, "
                              "appraises and advances)")
    if supersedes is None:
        heads = ledger.blessing_heads(rec.protocol_id)
        if len(heads) > 1:
            raise LedgerError(f"the blessing chain of {rec.protocol_id} has forked ({len(heads)} heads): "
                              "name --supersedes")
        supersedes = [h.bundle_bid for h in heads]
    b = BlessingRecord(bundle_bid=bid, protocol_id=rec.protocol_id, note=note, supersedes=sorted(supersedes),
                       rests_on=rests_on, **record_env(config))
    ledger.commit_blessing(b)
    return b


def promote(client: CvmClient, ledger: Ledger, config: LedgerConfig, summarizer: Summarizer, protocol: ProtocolDir,
            note: str = "", check: Optional[Callable[[], Optional[str]]] = None
            ) -> Tuple[BundleRecord, BundleRecord, List[Component], Optional[BlessingRecord], str]:
    """Run a command that writes, under the CVM, and advance its reference if
    and only if it exited cleanly and the run conforms: its protocol is the
    template's instance for the instance file the run itself recorded.
    Mechanical: no party's judgment is in it, and it does not wait for its
    inputs to be blessed. The appraisal reports whether they were; that is
    `anchored`, read afterwards, and it decides nothing here.

    `check` is the release's own test of the run, called once the run is
    clean and conforming and before the reference moves: it returns a reason
    not to advance, or None. It is how "the instance file is what this run's
    reports give" is asked while no tool derives it inside the run. Returns
    the two records, the components, the blessing or None, and why not."""
    if protocol.specification is None or not protocol.protocol_id.startswith(PROMOTE):
        raise LedgerError(f"{protocol.protocol_id} is not a promote: its chain is not {PROMOTE}<tool>.<command> under a specification")
    measurement, appraisal, components = attest(client, ledger, config, summarizer, protocol)
    v = appraisal.verdict
    if appraisal.bid not in clean_appraisals(ledger, measurement.bid):
        why = "a command did not exit cleanly" if v.result != "clean" else f"the run's protocol does not conform ({v.protocol})"
        return measurement, appraisal, components, None, why
    why = check() if check is not None else None
    if why:
        return measurement, appraisal, components, None, why
    blessing = bless(ledger, config, measurement.bid, note=note or "promote: commands exited cleanly, protocol conforms")
    return measurement, appraisal, components, blessing, ""


def show(ledger: Ledger, bid: str) -> Dict[str, Any]:
    """The record with what is derived from it: whether it is blessed, its
    judgments, and its provenance view."""
    rec = ledger.get(bid)
    out: Dict[str, Any] = {"key": f"bundle/{bid}", "record": rec.to_dict()}
    blessing = ledger.blessing_of(bid)
    out["blessed"] = blessing.to_dict() if blessing is not None else None
    later = ledger.superseded_by(bid)
    out["superseded_by"] = later.bundle_bid if later is not None else None
    out["judged_by"] = [{"bid": a.bid, "passed": a.verdict.passed if a.verdict else None,
                         "against": [g.ref for g in a.golden_provenance or [] if g.source != "request"]} for a in ledger.appraisals_of(bid)]
    out["incidents"] = [i.to_dict() for i in ledger.incidents_of(bid)]
    view = prov_view_of(ledger, bid)
    out["prov"] = {"values": view.values, "cvm_version": view.cvm_version, "conflicts": view.conflicts} if view else None
    return out
