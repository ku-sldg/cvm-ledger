"""Blessings and the provenance view of stored bundles."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .common import EvidenceLayoutError, LedgerError
from .config import LedgerConfig
from .ledger import BlessingRecord, BundleRecord, Ledger, ProvView, prov_values
from .runs import fetch_package, record_env


def prov_view_of(ledger: Ledger, bid: str) -> Optional[ProvView]:
    """The `prov:*` values of a stored bundle, laid out under the session its
    run was sent; None when the package carries none or cannot be fetched here."""
    try:
        _rec, payload, session = fetch_package(ledger, bid)
        return prov_values(payload, session)
    except (LedgerError, EvidenceLayoutError, ValueError):
        return None


def bless(ledger: Ledger, config: LedgerConfig, bid: str, note: str = "",
          supersedes: Optional[List[str]] = None) -> BlessingRecord:
    """Approve measurement bundle `bid` as the reference for its protocol. It
    must carry provenance, since later runs are judged against its slots. It
    supersedes the current chain head unless `supersedes` says otherwise; a
    forked chain must be named explicitly."""
    rec = ledger.get(bid)
    if rec.role != "measurement":
        raise LedgerError(f"{bid} is an {rec.role} bundle, not a measurement bundle")
    if prov_view_of(ledger, bid) is None:
        raise LedgerError(f"{bid} carries no provenance or cannot be fetched here")
    if supersedes is None:
        heads = ledger.blessing_heads(rec.protocol_id)
        if len(heads) > 1:
            raise LedgerError(f"the blessing chain of {rec.protocol_id} has forked ({len(heads)} heads): "
                              "name --supersedes")
        supersedes = [h.bundle_bid for h in heads]
    b = BlessingRecord(bundle_bid=bid, protocol_id=rec.protocol_id, note=note, supersedes=sorted(supersedes),
                       **record_env(config))
    ledger.commit_blessing(b)
    return b


def show(ledger: Ledger, bid: str) -> Dict[str, Any]:
    """The record with what is derived from it: assurance, freshness, whether
    it is blessed, its judgments, and its provenance view."""
    rec = ledger.get(bid)
    out: Dict[str, Any] = {"key": f"bundle/{bid}", "record": rec.to_dict(),
                           "assurance": rec.assurance, "freshness": rec.freshness}
    blessing = ledger.blessing_of(bid)
    out["blessed"] = blessing.to_dict() if blessing is not None else None
    later = ledger.superseded_by(bid)
    out["superseded_by"] = later.bundle_bid if later is not None else None
    out["judged_by"] = [{"bid": a.bid, "passed": a.verdict.passed if a.verdict else None,
                         "against": [g.ref for g in a.golden_provenance or []]} for a in ledger.appraisals_of(bid)]
    out["incidents"] = [i.to_dict() for i in ledger.incidents_of(bid)]
    view = prov_view_of(ledger, bid)
    out["prov"] = {"values": view.values, "cvm_version": view.cvm_version, "conflicts": view.conflicts} if view else None
    return out
