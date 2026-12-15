"""
Sync between ledgers: replay one ledger's history into another.

Records are content-keyed and immutable, so moving them is replay: each
source transaction the target lacks becomes one target transaction, written
through the same `commit_*` paths as a live run, after its blobs are copied.
A key already present with identical bytes is skipped; a bundle key present
with different bytes records a `nonce_reuse` incident in the target and
stops; a group whose dependencies the target lacks stops naming them. The
target assigns its own transaction numbers. Restartable at any point.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, Iterator, List, Optional, Set, Tuple

from pydantic import BaseModel

from .common import AlreadyPublishedError, DuplicateNonceError, LedgerError, NonceReuseError
from .config import LedgerConfig
from .ledger import BlessingRecord, BlobRef, BundleRecord, FileLedger, JudgedByRecord, Ledger, NonceReuseRecord, key_for

Include = Callable[[str, Any], bool]


class SyncReport(BaseModel):
    source: str
    target: str
    groups_seen: int = 0
    groups_written: int = 0
    records_written: int = 0
    records_skipped: int = 0
    blobs_copied: int = 0
    stopped: Optional[str] = None  # why the replay stopped short, if it did
    commit: Optional[str] = None  # the git target's commit, when it is one

    @property
    def ok(self) -> bool:
        return self.stopped is None

    def lines(self, verb: str = "") -> List[str]:
        out = [f"{verb + ' ' if verb else ''}{self.source} -> {self.target}: {self.groups_written} of {self.groups_seen} transactions written, "
               f"{self.records_written} records, {self.records_skipped} already present, {self.blobs_copied} blobs copied"]
        if self.commit:
            out.append(f"committed {self.commit[:12]}")
        if self.stopped:
            out.append(f"stopped: {self.stopped}")
        return out


# ── what a record points at ──────────────────────────────────────────────────


def blob_refs(rec: Any) -> List[BlobRef]:
    if isinstance(rec, BundleRecord):
        refs = [rec.blob] + (rec.request.blobs() if rec.request else [])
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


def sync(source: Ledger, target: Ledger, include: Include = everything) -> SyncReport:
    from .ledger_git import GitLedger

    for led in (source, target):
        if isinstance(led, GitLedger):
            led.refresh()
    report = _replay(source, target, include)
    if isinstance(target, GitLedger) and report.groups_written:
        note = f"sync from {report.source}: {report.groups_written} transactions, {report.records_written} records"
        if report.stopped:
            note += f" (stopped: {report.stopped})"
        report.commit = target.commit_and_push(note)
    return report


def _replay(source: Ledger, target: Ledger, include: Include) -> SyncReport:
    report = SyncReport(source=source.db_name(), target=target.db_name())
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
                return report
        if not needed:
            continue
        try:
            report.blobs_copied += copy_blobs(source, target, [b for r in needed for b in blob_refs(r)])
            if isinstance(target, FileLedger):
                target.sync_from = {"db": source.db_name(), "tx": tx, "head": head}
            report.records_written += write_group(target, needed)
            report.groups_written += 1
        except NonceReuseError as e:
            report.stopped = f"source tx {tx}: {e}"
            return report
        except AlreadyPublishedError:
            report.records_skipped += len(needed)
        except (LedgerError, OSError) as e:
            report.stopped = f"source tx {tx}: {e}"
            return report
        finally:
            if isinstance(target, FileLedger):
                target.sync_from = None
    return report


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
    report = sync(ledger, target)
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
