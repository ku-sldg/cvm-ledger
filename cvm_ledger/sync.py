"""
Sync between ledgers: replay one ledger's history into another.

Records are content-keyed and immutable, so moving them is replay: each
source transaction the target lacks becomes one target transaction, written
through the same `commit_*` paths as a live run, after its blobs are copied.
A key already present with identical bytes is skipped; a bundle key present
with different bytes records a `nonce_reuse` incident in the target and
stops; a group whose dependencies the target lacks stops naming them. The
target assigns its own transaction numbers. Restartable at any point.

Ingest: a bundle record must describe its archived package (the layout gives
the nonce, bid, hashes, signature and role; the summarizer re-reads a pushed
verdict), and a measurement that arrives by merge is appraised by the
receiving host's own CVM against its own reference. A ledger's verdicts are
its own; a pushed appraisal is kept as the pusher's claim.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, Iterator, List, Optional, Set, Tuple

from pydantic import BaseModel

from .common import APPRAISAL_NONCE_ID, MEASUREMENT_NONCE_ID, AlreadyPublishedError, DuplicateNonceError, EvidenceLayoutError, LedgerError, NonceReuseError, canonical_json
from .config import LedgerConfig
from .cvm import CvmClient
from .ledger import (BlessingRecord, BlobRef, BundleRecord, EvidenceLayoutError as _ELE, FileLedger, JudgedByRecord, Ledger,
                     NonceReuseRecord, describe_package, key_for)
from .summarizer import Summarizer, overall, check_evidence_type, nonce_key

Include = Callable[[str, Any], bool]


class SyncReport(BaseModel):
    source: str
    target: str
    groups_seen: int = 0
    groups_written: int = 0
    records_written: int = 0
    records_skipped: int = 0
    blobs_copied: int = 0
    appraised: int = 0  # merged measurements the target appraised with its own CVM
    appraisals_failed: int = 0  # of those, failing verdicts
    stopped: Optional[str] = None  # why the replay stopped short, if it did
    commit: Optional[str] = None  # the git target's commit, when it is one

    @property
    def ok(self) -> bool:
        return self.stopped is None

    def lines(self, verb: str = "") -> List[str]:
        out = [f"{verb + ' ' if verb else ''}{self.source} -> {self.target}: {self.groups_written} of {self.groups_seen} transactions written, "
               f"{self.records_written} records, {self.records_skipped} already present, {self.blobs_copied} blobs copied"]
        if self.appraised:
            out.append(f"appraised {self.appraised} merged measurements locally, {self.appraisals_failed} failed")
        if self.commit:
            out.append(f"committed {self.commit[:12]}")
        if self.stopped:
            out.append(f"stopped: {self.stopped}")
        return out


# ── what a record points at ──────────────────────────────────────────────────


def blob_refs(rec: Any) -> List[BlobRef]:
    if isinstance(rec, BundleRecord):
        refs = [rec.blob] + (rec.request.blobs() if rec.request else []) + ([rec.specification] if rec.specification else [])
        if rec.verdict is not None and rec.verdict.components_blob is not None:
            refs.append(rec.verdict.components_blob)
        return refs
    if isinstance(rec, NonceReuseRecord):
        return [rec.incoming.blob]
    return []


def copy_blobs(source: Ledger, target: Ledger, refs: List[BlobRef]) -> int:
    copied = 0
    for ref in refs:
        if target.blobs.get(ref) is not None:
            continue
        data = source.blobs.get(ref)
        if data is None:
            raise LedgerError(f"blob {ref.blob_sha256} is not in the source's blob store")
        put = target.blobs.put(data, ref.encoding)
        if put.blob_sha256 != ref.blob_sha256:
            raise LedgerError(f"blob {ref.blob_sha256} hashed to {put.blob_sha256} on copy")
        copied += 1
    return copied


# ── ingest: a record must describe its package ───────────────────────────────


class Ingest:
    """What the receiving host brings to a merge: its CVM, its summarizer, its identity."""

    def __init__(self, client: CvmClient, summarizer: Summarizer, config: LedgerConfig):
        self.client, self.summarizer, self.config = client, summarizer, config


Lookup = Callable[[str], Optional[BundleRecord]]


def check_bundle(rec: BundleRecord, ledger: Ledger, lookup: Lookup, summarizer: Optional[Summarizer] = None) -> None:
    """Refuse a record whose archived package does not give its fields. With a
    summarizer, the key is re-extracted, the type recomputed and a pushed
    appraisal's verdict re-read rather than believed."""
    from .appraise import (appraisal_branch, check_appraisal_inputs, check_input_goldens, component_class,
                           configuration_reference, reading, specification_of)
    from .conformance import check_bundle as conformance_of

    def bad(what: str) -> LedgerError:
        return LedgerError(f"bundle {rec.bid[:16]}… does not describe its package: {what}")

    payload = ledger.blobs.package(rec)
    session = ledger.blobs.request_input(rec, "session")
    if payload is None or not isinstance(session, dict):
        raise bad("package or session not in the blob store")
    try:
        desc = describe_package(payload, session)
    except _ELE as e:
        raise bad(str(e)) from e
    if desc.span_for("hashevidence") is not None and rec.role != "appraisal":
        raise bad("an appraisal package recorded as a measurement")
    if desc.span_for("hashevidence") is None and rec.role == "appraisal":
        raise bad("no hashevidence span: not an appraisal package")
    for name, got, want in (("rawev_sha256", desc.rawev_sha256, rec.rawev_sha256), ("rawev_count", desc.rawev_count, rec.rawev_count),
                            ("response_sha256", desc.response_sha256, rec.response_sha256), ("signature", desc.signature, rec.signature)):
        if got != want:
            raise bad(f"{name} is {got!r} in the package, {want!r} on the record")
    term, evidence = ledger.blobs.request_input(rec, "term"), ledger.blobs.request_input(rec, "evidence")
    if term is None or evidence is None:
        raise bad("term or input evidence not in the blob store")
    if summarizer is not None:  # the type is a function of the archived term and input evidence; the key is in the package
        try:
            check_evidence_type(payload, term, evidence, session, summarizer)
            nonce_id = APPRAISAL_NONCE_ID if rec.role == "appraisal" else MEASUREMENT_NONCE_ID
            if nonce_key(payload, session, summarizer, nonce_id) != rec.bid:
                raise LedgerError("bid is not the nonce the package carries")
        except LedgerError as e:
            raise bad(str(e)) from e
    if rec.role != "appraisal":
        return
    judged = lookup(rec.inputs[0].bid)
    if judged is None or judged.role != "measurement":
        raise bad(f"judged bundle {rec.inputs[0].bid[:16]}… is not a measurement in the ledger")
    try:
        branch, binding = appraisal_branch(payload, session)
        check_appraisal_inputs(evidence, session, judged, bytes.fromhex(rec.bid), binding)
    except LedgerError as e:
        raise bad(str(e)) from e
    if binding != rec.inputs[0].binding_hash:
        raise bad("the recorded binding_hash is not the package's hashevidence slot")
    if summarizer is None:
        return
    if rec.specification != judged.specification:
        raise bad("the appraisal does not carry the specification of the bundle it judged")
    provenance = [g for g in rec.golden_provenance if g.source != "request"]
    try:
        spec = specification_of(ledger, judged)
        if spec is None:  # one reference: its archived documents gave the input goldens
            ref_bid = configuration_reference(provenance)
            ref = lookup(ref_bid) if ref_bid else None
            if ref is None or ref.role != "measurement":
                raise bad("the reference the goldens came from is not a measurement in the ledger")
        else:  # under a specification the input goldens are the judged run's own
            ref = judged
        check_input_goldens(evidence, ledger, ref, judged, summarizer)
    except LedgerError as e:
        raise bad(str(e)) from e
    comps = summarizer.summarize(branch, session)
    v = rec.verdict
    classes = [component_class(c, spec, judged.protocol_id) for c in comps] if spec is not None else None
    held_all = overall(comps)
    if classes is not None:
        r = reading(comps, classes, provenance)
        held_all = r["components_held"] and v.protocol == "conforms"
        if (v.result, v.anchored, v.stack) != (r["result"], r["anchored"], r["stack"]) or \
                [f.cls for f in v.failing] != [k for c, k in zip(comps, classes) if not c.passed]:
            raise bad("the verdict's reading or a component's class is not what the specification and the package give")
        if v.protocol != "unchecked":  # checked against a named instance file: check it again
            conf = conformance_of(ledger, judged, v.protocol_instance)
            if conf is None or conf.status != v.protocol:
                raise bad("the protocol's conformance is not what its archived documents and the named instance file give")
    if v.passed != held_all or v.components_total != len(comps) or \
            [(f.targ_id, f.appr_asp) for f in v.failing] != [(c.targ_id, c.appr_asp) for c in comps if not c.passed]:
        raise bad("the verdict is not what the summarizer reads from the package")
    comp_json = canonical_json([c.model_dump(mode="json") for c in comps])
    if v.components_blob is not None and ledger.blobs.get(v.components_blob) != comp_json:
        raise bad("the components blob is not the summarizer's reading")


def appraise_locally(target: Ledger, bundles: List[BundleRecord], ingest: Ingest, report: "SyncReport") -> None:
    """The receiving host's own verdict on each merged measurement, against its
    own chain heads. Skipped for a head itself, for a protocol with no
    reference unless the measurement carries a specification (its targets then
    have chains of their own), and when this host's appraiser already judged
    the bundle."""
    from .appraise import accepted, appraise, classify
    from .config import load_appraiser_id

    me = ingest.config.appraiser_id or load_appraiser_id(ingest.config.state_dir)
    for rec in bundles:
        if rec.role != "measurement":
            continue
        head = target.head_blessing(rec.protocol_id)  # raises on a fork: the host cannot say what the reference is
        if (head is None and rec.specification is None) or (head is not None and head.bundle_bid == rec.bid):
            continue
        if any(a.appraiser_id == me for a in target.appraisals_of(rec.bid)):
            continue
        _arec, comps = appraise(ingest.client, target, ingest.config, ingest.summarizer, rec.bid)
        report.appraised += 1
        if not accepted(comps, classify(target, rec.bid, comps)):
            report.appraisals_failed += 1


# ── the replay ───────────────────────────────────────────────────────────────


def tx_groups(ledger: Ledger) -> Iterator[Tuple[int, List[Tuple[str, Any]]]]:
    """The history as (tx, [(key, record)...]) in transaction order."""
    current: Optional[int] = None
    group: List[Tuple[str, Any]] = []
    for tx, key, rec in ledger.history():
        if current is not None and tx != current:
            yield current, group
            group = []
        current = tx
        group.append((key, rec))
    if current is not None:
        yield current, group


def everything(_key: str, _rec: Any) -> bool:
    return True


def references(source: Ledger, protocol_ids: List[str]) -> Include:
    """The blessing chains of the named protocols, the bundles they bless and
    the incidents against those bundles: what a machine needs to appraise."""
    blessed: Set[str] = set()
    for pid in protocol_ids:
        blessed |= {b.bundle_bid for _tx, b in source.blessings(pid)}

    def include(key: str, rec: Any) -> bool:
        if isinstance(rec, BlessingRecord):
            return rec.protocol_id in protocol_ids
        if isinstance(rec, BundleRecord):
            return rec.bid in blessed
        if isinstance(rec, NonceReuseRecord):
            return rec.bid in blessed
        return False

    return include


def write_group(target: Ledger, records: List[Any]) -> int:
    """One source transaction into the target: bundles together (pointers are
    regenerated), then blessings, then incidents. Returns records written."""
    bundles = [r for r in records if isinstance(r, BundleRecord)]
    written = 0
    if bundles:
        receipt = target.commit_bundles(bundles)
        written += len(receipt.keys)
    for r in records:
        if isinstance(r, BlessingRecord):
            target.commit_blessing(r)
            written += 1
        elif isinstance(r, NonceReuseRecord):
            target.commit_incident(r)
            written += 1
        elif not isinstance(r, (BundleRecord, JudgedByRecord)):
            raise LedgerError(f"sync: no replay rule for record kind '{r.kind}'")
    return written


def sync(source: Ledger, target: Ledger, include: Include = everything, ingest: Optional[Ingest] = None,
         check: bool = True) -> SyncReport:
    """`ingest`: the receiving host re-reads pushed verdicts and appraises
    merged measurements. `check=False` (backups) copies without describing."""
    from .ledger_git import GitLedger

    for led in (source, target):
        if isinstance(led, GitLedger):
            led.refresh()
    report, merged = _replay(source, target, include, (ingest.summarizer if ingest and check else check))
    if ingest is not None and merged:
        try:  # after the whole replay, so a pusher's own appraisal of a measurement counts as already judged
            appraise_locally(target, merged, ingest, report)
        except LedgerError as e:
            report.stopped = (report.stopped + "; " if report.stopped else "") + f"local appraisal: {e}"
    if isinstance(target, GitLedger) and report.groups_written:
        note = f"sync from {report.source}: {report.groups_written} transactions, {report.records_written} records"
        if report.stopped:
            note += f" (stopped: {report.stopped})"
        report.commit = target.commit_and_push(note)
    return report


def _replay(source: Ledger, target: Ledger, include: Include, check: Any) -> Tuple[SyncReport, List[BundleRecord]]:
    """`check`: False to copy blindly, True to describe, a Summarizer to also re-read verdicts."""
    report = SyncReport(source=source.db_name(), target=target.db_name())
    merged: List[BundleRecord] = []
    head = source.state().get("tx_hash_hex", "")
    for tx, group in tx_groups(source):
        wanted = [(k, r) for k, r in group if include(k, r)]
        if not wanted:
            continue
        report.groups_seen += 1
        needed: List[Any] = []
        for key, rec in wanted:
            existing = target.get_record(key)
            if existing is None:
                needed.append(rec)
            elif isinstance(rec, JudgedByRecord) or existing.canonical() == rec.canonical():
                report.records_skipped += 1  # pointers are the target's own derivation: present is enough
            elif isinstance(rec, BundleRecord):
                needed.append(rec)  # commit_bundles records the incident and refuses
            else:
                report.stopped = f"source tx {tx}: {key} is in the target with different content"
                return report, merged
        if not needed:
            continue
        try:
            report.blobs_copied += copy_blobs(source, target, [b for r in needed for b in blob_refs(r)])
            bundles = [r for r in needed if isinstance(r, BundleRecord)]
            if check:
                in_group = {b.bid: b for b in bundles}

                def lookup(bid: str) -> Optional[BundleRecord]:
                    return in_group.get(bid) or (target.get(bid) if target.exists(f"bundle/{bid}") else None)

                for b in bundles:
                    check_bundle(b, target, lookup, check if isinstance(check, Summarizer) else None)
            if isinstance(target, FileLedger):
                target.sync_from = {"db": source.db_name(), "tx": tx, "head": head}
            report.records_written += write_group(target, needed)
            report.groups_written += 1
            merged.extend(bundles)
        except NonceReuseError as e:
            report.stopped = f"source tx {tx}: {e}"
            return report, merged
        except AlreadyPublishedError:
            report.records_skipped += len(needed)
        except (LedgerError, OSError) as e:
            report.stopped = f"source tx {tx}: {e}"
            return report, merged
        finally:
            if isinstance(target, FileLedger):
                target.sync_from = None
    return report, merged


# ── backup before a merge ────────────────────────────────────────────────────


class BackupError(LedgerError):
    pass


def backup(ledger: Ledger, config: LedgerConfig) -> SyncReport:
    """Replay the whole ledger into the configured backup and check that every
    key arrived. Fails closed: no backup configured, a replay that stopped, or
    a rejected push is an error, so a merge never starts on an unbacked ledger."""
    if not config.backup:
        raise BackupError("no backup configured: set CVM_LEDGER_BACKUP to a locator (git:<clone> recommended) or pass --no-backup")
    target = open_locator(config.backup, config)
    if target.db_name() == ledger.db_name() and isinstance(target, type(ledger)):
        raise BackupError(f"backup {config.backup} is the ledger itself")
    report = sync(ledger, target, check=False)
    if report.stopped:
        raise BackupError(f"backup to {config.backup} incomplete: {report.stopped}")
    missing = [key for _tx, key, _rec in ledger.history() if not target.exists(key)]
    if missing:
        raise BackupError(f"backup to {config.backup} is missing {len(missing)} records, first {missing[0]}")
    return report


# ── locators ─────────────────────────────────────────────────────────────────

_IMMUDB = re.compile(r"^immudb://(?:(?P<user>[^@/]+)@)?(?P<host>[^:/]+)(?::(?P<port>\d+))?/(?P<db>[^/]+)$")


def open_locator(spec: str, config: LedgerConfig) -> Ledger:
    """A ledger by name: a directory (file backend), `immudb://user@host:port/db`
    (password from the configured secret), or `git:<clone path>`."""
    if spec.startswith("git:"):
        from .ledger_git import GitLedger

        return GitLedger(spec[4:])
    m = _IMMUDB.match(spec)
    if m:
        from .ledger_immudb import ImmudbLedger

        cfg = config.model_copy(update={k: v for k, v in {
            "host": m["host"], "port": int(m["port"]) if m["port"] else None,
            "db": m["db"], "user": m["user"]}.items() if v is not None})
        return ImmudbLedger(cfg)
    if spec.startswith("immudb:"):
        raise LedgerError(f"bad immudb locator {spec!r}: expected immudb://user@host:port/db")
    return FileLedger(spec)
