"""
Append-only ledger of Copland bundles, schema cvm-ledger/v1.

Every CVM run produces one signed package over a nonce the requester issued;
the ledger records it as one `bundle` keyed by that nonce (its hex). A
measurement is about the target system; an appraisal is about the bundle it
names as input and carries its own `verdict`. `judged_by/<input>/<appraisal>`
pointers make a bundle's judgments one prefix scan; a `blessing` is the
operator's approval of one measurement bundle as the reference other runs of
its protocol are judged against. Three kinds, nothing written about a run
after its batch.

The tool identifies and describes evidence (hashes bytes to key it, reads
evidence structure to label it); the CVM judges. The one check owned here
is refusing a bundle id the ledger already holds.

This module holds the records, the package inspection helpers, the `Ledger`
interface and `FileLedger` (a JSONL hash chain for tests and the no-server
fallback). immudb lives in `ledger_immudb.py`.
"""

from __future__ import annotations

import base64
import fcntl
import gzip
import json
import os
import re
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, Iterator, List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .common import (  # noqa: F401  (re-exported)
    AlreadyPublishedError,
    NonceReuseError,
    CHECK_NONCE_ASP,
    GENESIS,
    NONCE_BYTES,
    NONCE_EVT,
    SIG_ASPS,
    DuplicateNonceError,
    EvidenceLayoutError,
    LedgerError,
    LedgerIntegrityError,
    canonical_json,
    sha256_hex,
    utc_now,
)

SCHEMA = "cvm-ledger/v1"
Role = Literal["measurement", "appraisal"]
ACTION_RUN = "RUN"

# ── the CVM's provenance events (copland-spec Built_In_Params.v) ────────────
# Served by the CVM's dispatcher before the manifest is consulted; typed by a
# built-in fragment a session may repeat verbatim but not retype.
PROV_PREFIX = "prov:"
PROV_SELF, PROV_VERSION, PROV_INPUT, PROV_ASP = "prov:self", "prov:version", "prov:input", "prov:asp"
PROV_INPUT_KEY, PROV_ASP_KEY = "input", "asp"
PROV_INPUTS = ("manifest", "session", "term", "evidence")  # in execution order
_PROV_EXT_NONE = {"FWD": {"FWD": "EXTEND", "_BODY": 1, "EvInSig": "NONE"}, "ATTRS": []}
PROV_ASP_TYPES: Dict[str, dict] = {a: _PROV_EXT_NONE for a in (PROV_SELF, PROV_VERSION, PROV_INPUT, PROV_ASP)}
PROV_APPR = "goldenbytes_appr"
PROV_ASP_COMPS: Dict[str, str] = {a: PROV_APPR for a in PROV_ASP_TYPES}
STACK_KEYS = ("self", "version")  # plus one `asp:<id>` per measured ASP id
INPUT_KEYS = tuple(f"input:{w}" for w in PROV_INPUTS)


def prov_slot_name(asp_id: str, args: Optional[dict]) -> str:
    """`self`, `version`, `input:<which>` or `asp:<id>`; "" for a non-prov event."""
    args = args or {}
    if asp_id == PROV_INPUT:
        return f"input:{args.get(PROV_INPUT_KEY, '')}"
    if asp_id == PROV_ASP:
        return f"asp:{args.get(PROV_ASP_KEY, '')}"
    if asp_id.startswith(PROV_PREFIX):
        return asp_id[len(PROV_PREFIX):]
    return ""


def is_prov_asp(asp_id: str) -> bool:
    return asp_id.startswith(PROV_PREFIX)


# ── records ──────────────────────────────────────────────────────────────────


class LedgerRecord(BaseModel):
    """Common envelope. Unknown fields are preserved; None fields are omitted
    from the stored form so a measurement never shows appraisal-only keys."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    schema_version: str = Field(default=SCHEMA, alias="schema")
    kind: str
    bid: Optional[str] = None
    created_at: str = Field(default_factory=utc_now)
    committer_fp: str = ""
    tool_version: str = ""
    appraiser_id: str = ""

    def to_dict(self) -> dict:
        return self.model_dump(by_alias=True, mode="json", exclude_none=True)

    def canonical(self) -> bytes:
        return canonical_json(self.to_dict())

    def content_sha256(self) -> str:
        return sha256_hex(self.canonical())

    def envelope(self) -> dict:
        return dict(committer_fp=self.committer_fp, tool_version=self.tool_version,
                    appraiser_id=self.appraiser_id)


class SlotRef(BaseModel):
    """Where an event's output sits in the flat RawEv list; a reading tool, never stored."""

    slot: int
    asp: str
    asp_targid: Optional[str] = None


class SignatureInfo(BaseModel):
    """By which ASP the package is signed; the verifying key is the envelope's `committer_fp`."""

    asp: str


class Location(BaseModel):
    """One place a blob is: `store` is `local` or a configured store id;
    `path` is the blob's filename, relative to whichever store holds it."""

    store: str
    path: str


class BlobRef(BaseModel):
    blob_sha256: str
    blob_bytes: int
    encoding: str = "gzip+json"
    locations: List[Location] = []


BLOB_EXT = {"gzip+json": ".json.gz", "json": ".json"}


class BlobStore:
    """Content-addressed files under one root, `<sha256><ext>`. A record's
    locations are filenames, so a ledger tree moves as a unit and a receiving
    store resolves by hash."""

    def __init__(self, root: str | Path):
        self.root = Path(root)

    def put(self, data: bytes, encoding: str = "gzip+json") -> BlobRef:
        sha = sha256_hex(data)
        name = sha + BLOB_EXT[encoding]
        path = self.root / name
        if not path.exists():
            self.root.mkdir(parents=True, exist_ok=True)
            tmp = self.root / f".{name}.{os.getpid()}"
            tmp.write_bytes(data)
            os.replace(tmp, path)
        return BlobRef(blob_sha256=sha, blob_bytes=len(data), encoding=encoding,
                       locations=[Location(store="local", path=name)])

    def get(self, ref: BlobRef) -> Optional[bytes]:
        """The bytes, or None when this store lacks them; refuses bytes that do not hash as stated."""
        names = [Path(l.path).name for l in ref.locations] + [ref.blob_sha256 + BLOB_EXT.get(ref.encoding, "")]
        for name in dict.fromkeys(names):
            path = self.root / name
            if path.is_file():
                data = path.read_bytes()
                if sha256_hex(data) != ref.blob_sha256:
                    raise LedgerIntegrityError(f"{path} does not hash to {ref.blob_sha256}")
                return data
        return None

    def package(self, rec: "BundleRecord") -> Optional[list]:
        """A bundle's archived package, or None."""
        data = self.get(rec.blob)
        if data is None:
            return None
        try:
            obj = json.loads(gzip.decompress(data) if rec.blob.encoding.startswith("gzip") else data)
        except (OSError, ValueError):
            return None
        return obj["PAYLOAD"] if isinstance(obj, dict) and "PAYLOAD" in obj else obj

    def request_input(self, rec: "BundleRecord", which: str) -> Optional[Any]:
        """One of a bundle's archived inputs, parsed, or None."""
        if rec.request is None:
            return None
        data = self.get(rec.request[which])
        if data is None:
            return None
        try:
            return json.loads(data)
        except ValueError:
            return None

    def specification_text(self, rec: "BundleRecord") -> Optional[str]:
        """The specification, with its root bindings, a bundle was measured under; None for one taken without."""
        data = self.get(rec.specification) if rec.specification is not None else None
        return data.decode() if data is not None else None

    def prov_view(self, rec: "BundleRecord") -> Optional["ProvView"]:
        payload = self.package(rec)
        session = self.request_input(rec, "session")
        if payload is None or not isinstance(session, dict):
            return None
        try:
            return prov_values(payload, session)
        except EvidenceLayoutError:
            return None


class InputRef(BaseModel):
    """A bundle this run took as initial evidence. `binding_hash` is the
    `hashevidence` slot: the digest of this run's nonce followed by the
    judged bundle's flattened RawEv bytes."""

    bid: str
    binding_hash: Optional[str] = None


class FailingComponent(BaseModel):
    targ_id: Optional[str] = None
    appr_asp: str = ""
    reason: str = ""
    cls: str = ""  # under a specification: integrity | result | anchoring | stack


class Verdict(BaseModel):
    """An appraisal bundle's reading. Without a specification, `passed`:
    every component held. Under one the reading is taken apart
    (appraise.py): `result`, the commands' own verdicts; `anchored`, every
    target matched its reference; `stack`, the CVM's and the ASPs' digests
    against the blessed primitives; `protocol`, the conformance tool's
    statement about the protocol that ran, with the instance file it was
    checked against; and `passed`, all of it."""

    passed: bool
    result: Optional[Literal["clean", "failed", "none"]] = None
    anchored: Optional[bool] = None
    stack: Optional[Literal["blessed", "unblessed", "changed"]] = None
    protocol: Optional[Literal["conforms", "differs", "unchecked"]] = None
    protocol_differences: List[str] = []
    protocol_instance: Optional[str] = None  # the bundle whose recorded instance file the protocol was checked against
    components_total: int = 0
    failing: List[FailingComponent] = []
    components_blob: Optional[BlobRef] = None
    interpreter: str = "verified-summary"


class RequestFiles(BaseModel):
    """The four inputs of the run as sent, each a content-addressed `json` blob."""

    manifest: BlobRef
    session: BlobRef
    term: BlobRef
    evidence: BlobRef

    def blobs(self) -> List[BlobRef]:
        return [self.manifest, self.session, self.term, self.evidence]

    def __getitem__(self, which: str) -> BlobRef:
        return getattr(self, which)


class GoldenProvenance(BaseModel):
    """Where the goldens an appraisal compared against came from: a
    `blessing/` or `bundle/` key whose slots (and, for the `input:*` slots,
    whose archived documents' digests) were injected for `targets`, or
    `request`: the verified tool's digest of a document of the judged
    bundle's own archived request (design.md §15). Under a specification there
    is one entry per chain: `missing` lists the targets of a chain with no
    head (they cannot match), `live` the results no golden judges, and
    `recorded` what a promote wrote, measured under the signature and judged
    against nothing."""

    source: Literal["bundle", "blessing", "request", "missing", "live", "recorded"]
    ref: Optional[str] = None
    chain: Optional[str] = None
    targets: List[str] = []
    asp: Optional[str] = None

    @model_validator(mode="after")
    def _ref_rule(self) -> "GoldenProvenance":
        if self.source in ("bundle", "blessing") and not self.ref:
            raise ValueError(f"golden_provenance source '{self.source}' needs a ref")
        return self


class BundleRecord(LedgerRecord):
    """One record per CVM run output."""

    kind: Literal["bundle"] = "bundle"
    bid: str
    role: Role
    protocol_id: str
    response_sha256: str
    blob: BlobRef
    rawev_count: int
    rawev_sha256: str
    signature: SignatureInfo  # every bundle is signed; the bid is its nonce, so it is nonced
    error: str = ""  # a measurement whose live appraisal run failed, recorded alone: why
    inputs: Optional[List[InputRef]] = None  # appraisal only
    verdict: Optional[Verdict] = None  # appraisal only
    golden_provenance: Optional[List[GoldenProvenance]] = None  # appraisal only
    request: Optional[RequestFiles] = None
    specification: Optional[BlobRef] = None  # what the measurement ran under, with its root bindings; an appraisal carries its judged bundle's

    @model_validator(mode="after")
    def _role_invariants(self) -> "BundleRecord":
        if not re.fullmatch(f"[0-9a-f]{{{2 * NONCE_BYTES}}}", self.bid):
            raise ValueError(f"bid is not the hex of a {NONCE_BYTES}-byte nonce")
        if self.role == "appraisal":
            if not self.inputs or self.verdict is None:
                raise ValueError("an appraisal bundle needs inputs and a verdict")
            if not self.golden_provenance:
                raise ValueError("an appraisal bundle needs golden_provenance")
        else:
            if self.inputs:
                raise ValueError(f"a {self.role} bundle takes no inputs")
            if self.verdict is not None or self.golden_provenance:
                raise ValueError(f"a {self.role} bundle carries no verdict")
        return self


class JudgedByRecord(LedgerRecord):
    """Pointer: `bid` (the judged bundle) -> `appraisal_bid`."""

    kind: Literal["judged_by"] = "judged_by"
    bid: str
    appraisal_bid: str


class BlessingRecord(LedgerRecord):
    """The operator's approval of a measurement bundle as the reference for
    its protocol. One blessing per bundle. `supersedes` names the blessings
    (by bundle bid) this one replaces: the protocol's reference is the chain
    head, the blessing no other supersedes, so order of arrival carries no
    meaning."""

    kind: Literal["blessing"] = "blessing"
    bundle_bid: str
    protocol_id: str
    note: str = ""
    supersedes: List[str] = []
    rests_on: List[str] = []  # appraisal bids: for a promote, the ones that show its commands exited cleanly


class PackageIdentity(BaseModel):
    response_sha256: str
    rawev_sha256: str
    protocol_id: str
    role: Role


class ExistingPackage(PackageIdentity):
    appraiser_id: str = ""
    committer_fp: str = ""


class IncomingPackage(PackageIdentity):
    blob: BlobRef  # the refused package, archived for forensics


class NonceReuseRecord(LedgerRecord):
    """A different package arrived under a nonce already in the ledger. The
    bundle keyspace keeps the first; this keeps the event and the second
    package. First writer wins is a storage rule, not a verdict."""

    kind: Literal["nonce_reuse"] = "nonce_reuse"
    bid: str
    existing: ExistingPackage
    incoming: IncomingPackage


RECORD_TYPES = {"bundle": BundleRecord, "judged_by": JudgedByRecord, "blessing": BlessingRecord,
                "nonce_reuse": NonceReuseRecord}
RECORD_PREFIXES = tuple(f"{k}/" for k in RECORD_TYPES)


def parse_record(data: dict) -> Any:
    """Rebuild the typed record from its stored dict; unknown kinds stay generic."""
    cls = RECORD_TYPES.get(data.get("kind", ""), LedgerRecord)
    return cls.model_validate(data)


def key_for(record: Any) -> str:
    k = record.kind
    if k == "bundle":
        return f"bundle/{record.bid}"
    if k == "judged_by":
        return f"judged_by/{record.bid}/{record.appraisal_bid}"
    if k == "blessing":
        return f"blessing/{record.bundle_bid}"
    if k == "nonce_reuse":
        return f"nonce_reuse/{record.bid}/{record.incoming.rawev_sha256}"
    raise LedgerError(f"no key rule for record kind '{k}'")


# ── package inspection: identify and describe, never judge ───────────────────


class SlotSpan(BaseModel):
    """One event's output span in the flat RawEv list (DFS order, newest first).

    `companion` marks an appraiser event (a value of the session's ASP_Comps);
    `retained` marks the appraised bytes an EXTEND companion keeps beneath its
    verdict; `input` marks events beneath a `hashevidence` node, which belong
    to another package."""

    asp: str
    plc: str = ""
    args: Dict[str, Any] = {}
    start: int
    count: int
    companion: bool = False
    retained: bool = False
    input: bool = False
    nonce_id: Optional[int] = None  # set on a nonce slot (`asp == NONCE_EVT`)

    @property
    def asp_targid(self) -> Optional[str]:
        t = self.args.get("asp_targid")
        return str(t) if t else None


def _fwd_of(asp_types: dict, asp_id: str) -> Tuple[str, int]:
    t = asp_types.get(asp_id)
    if t is None and is_prov_asp(asp_id):
        t = PROV_ASP_TYPES.get(asp_id)
    if not isinstance(t, dict):
        raise EvidenceLayoutError(f"ASP '{asp_id}' is not in the session's ASP_Types")
    fwd = t.get("FWD", t)
    kind = fwd.get("FWD") if isinstance(fwd, dict) else None
    size = fwd.get("_BODY") if isinstance(fwd, dict) else None
    if kind not in ("EXTEND", "REPLACE") or not isinstance(size, int):
        raise EvidenceLayoutError(f"ASP '{asp_id}': unsupported or incomplete FWD type {t!r}")
    return kind, size


def appraised_node(sub: Any) -> Any:
    """The event a companion judged, an `asp_evt` or a `nonce_evt`: a path of
    left_evt/right_evt wrappers (outermost = innermost split choice) over
    the original evidence type."""
    dirs: List[str] = []
    node = sub
    while isinstance(node, dict) and node.get("EvidenceT_CONSTRUCTOR") in ("left_evt", "right_evt"):
        dirs.append(node["EvidenceT_CONSTRUCTOR"])
        b = node.get("EvidenceT_BODY")
        node = b if isinstance(b, dict) else (b[0] if b else None)
    for d in reversed(dirs):
        if not (isinstance(node, dict) and node.get("EvidenceT_CONSTRUCTOR") == "split_evt"):
            break
        node = node["EvidenceT_BODY"][0 if d == "left_evt" else 1]
    return node if isinstance(node, dict) and node.get("EvidenceT_CONSTRUCTOR") in ("asp_evt", "nonce_evt") else None


def slot_layout(et: Any, session: dict) -> List[SlotSpan]:
    """Lay the evidence type out against the flat RawEv list, mirroring the
    CVM's bundling: an EXTEND event's output is prepended to what it extended,
    a REPLACE event's output stands in for it, splits lay out left then
    right. A companion (a value of ASP_Comps, or `check_nonce`, which the
    spec appoints for nonces) contributes its verdict slots, plus (EXTEND)
    the bytes of the event it judged, which the CVM retains."""
    ctx = session.get("Session_Context") or {}
    asp_types = ctx.get("ASP_Types") or {}
    companions = set((ctx.get("ASP_Comps") or {}).values()) | {CHECK_NONCE_ASP}  # the nonce's companion is built in
    spans: List[SlotSpan] = []
    cursor = [0]
    depth_input = [0]

    def measured_size(node: Any) -> int:
        if not isinstance(node, dict):
            raise EvidenceLayoutError(f"malformed evidence type node {node!r}")
        ctor = node.get("EvidenceT_CONSTRUCTOR")
        body = node.get("EvidenceT_BODY")
        if ctor == "mt_evt":
            return 0
        if ctor == "nonce_evt":
            return 1
        if ctor == "asp_evt":
            _plc, params, sub = body
            kind, size = _fwd_of(asp_types, params.get("ASP_ID", ""))
            return size + (measured_size(sub) if kind == "EXTEND" else 0)
        if ctor == "split_evt":
            return measured_size(body[0]) + measured_size(body[1])
        if ctor in ("left_evt", "right_evt"):
            return measured_size(body if isinstance(body, dict) else body[0])
        raise EvidenceLayoutError(f"unknown evidence constructor {ctor!r}")

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            raise EvidenceLayoutError(f"malformed evidence type node {node!r}")
        ctor = node.get("EvidenceT_CONSTRUCTOR")
        body = node.get("EvidenceT_BODY")
        if ctor == "mt_evt":
            return
        if ctor == "nonce_evt":
            spans.append(SlotSpan(asp=NONCE_EVT, start=cursor[0], count=1, nonce_id=body))
            cursor[0] += 1
            return
        if ctor == "asp_evt":
            plc, params, sub = body
            asp_id = params.get("ASP_ID", "")
            kind, size = _fwd_of(asp_types, asp_id)
            is_companion = asp_id in companions
            spans.append(SlotSpan(asp=asp_id, plc=str(plc), args=dict(params.get("ASP_ARGS") or {}),
                                  start=cursor[0], count=size, companion=is_companion,
                                  input=depth_input[0] > 0))
            cursor[0] += size
            if is_companion:
                if kind == "EXTEND":
                    judged = appraised_node(sub)
                    if judged is None:
                        raise EvidenceLayoutError(f"EXTEND companion '{asp_id}': cannot locate the judged event")
                    kept = measured_size(judged)
                    if judged["EvidenceT_CONSTRUCTOR"] == "nonce_evt":
                        spans.append(SlotSpan(asp=NONCE_EVT, start=cursor[0], count=kept, retained=True,
                                              nonce_id=judged["EvidenceT_BODY"]))
                    else:
                        jp = judged["EvidenceT_BODY"][1]
                        spans.append(SlotSpan(asp=jp.get("ASP_ID", ""), plc=str(judged["EvidenceT_BODY"][0]),
                                              args=dict(jp.get("ASP_ARGS") or {}), start=cursor[0],
                                              count=kept, retained=True))
                    cursor[0] += kept
                return
            if kind == "EXTEND":
                if asp_id == "hashevidence":
                    depth_input[0] += 1
                    walk(sub)
                    depth_input[0] -= 1
                else:
                    walk(sub)
            return
        if ctor == "split_evt":
            walk(body[0])
            walk(body[1])
            return
        if ctor in ("left_evt", "right_evt"):
            walk(body if isinstance(body, dict) else body[0])
            return
        raise EvidenceLayoutError(f"unknown evidence constructor {ctor!r}")

    walk(et)
    return spans


def rawev_bytes(payload: list) -> List[bytes]:
    return [base64.b64decode(s) for s in payload[0].get("RawEv", [])]


class PackageDescription(BaseModel):
    """What can be said about a package by looking at it (no judgment)."""

    rawev_count: int
    response_sha256: str  # canonical JSON of the whole payload
    rawev_sha256: str  # sha256 over the flattened RawEv bytes (= hashevidence)
    spans: List[SlotSpan]
    bid: Optional[str] = None  # the nonce's hex, set by `runs.describe` from the verified extractor
    nonce_id: Optional[int] = None
    signature_ref: Optional[SlotRef] = None
    signature: Optional[SignatureInfo] = None

    def span_for(self, asp: str, asp_targid: Optional[str] = None) -> Optional[SlotSpan]:
        for sp in self.spans:
            if sp.asp == asp and (asp_targid is None or sp.asp_targid == asp_targid):
                return sp
        return None

    def slots_by_target(self, raw: List[str]) -> Dict[str, str]:
        """RawEv (base64) of every measurement event that carries an
        `asp_targid`, plus every `prov:*` event by slot name: the goldens a
        reference bundle supplies."""
        out: Dict[str, str] = {}
        for sp in self.spans:
            if sp.input or sp.companion or sp.retained or sp.count != 1 or sp.start >= len(raw):
                continue
            name = prov_slot_name(sp.asp, sp.args) if is_prov_asp(sp.asp) else sp.asp_targid
            if name and name not in out:
                out[name] = raw[sp.start]
        return out


def describe_package(payload: list, session: dict) -> PackageDescription:
    """Describe a raw package `[RawEv-dict, EvidenceT]` against its session:
    lay it out, hash it, find the signature. The nonce is the verified
    extractor's to find (`runs.describe`). Raises EvidenceLayoutError when
    the layout does not account for every slot."""
    if not isinstance(payload, list) or len(payload) < 2:
        raise EvidenceLayoutError("payload is not [RawEv, EvidenceT]")
    raw = rawev_bytes(payload)
    spans = slot_layout(payload[1], session)
    accounted = sum(sp.count for sp in spans)
    if accounted != len(raw):
        raise EvidenceLayoutError(f"evidence type accounts for {accounted} slots, RawEv has {len(raw)}")

    sigs = [sp for sp in spans if sp.asp in SIG_ASPS and not sp.input]
    signature_ref: Optional[SlotRef] = None
    signature: Optional[SignatureInfo] = None
    if sigs:
        sp = sigs[0]
        signature_ref = SlotRef(slot=sp.start, asp=sp.asp, asp_targid=sp.asp_targid)
        signature = SignatureInfo(asp=sp.asp)

    return PackageDescription(
        rawev_count=len(raw), response_sha256=sha256_hex(canonical_json(payload)),
        rawev_sha256=sha256_hex(b"".join(raw)), spans=spans, signature_ref=signature_ref, signature=signature)


# ── the provenance view of a package ─────────────────────────────────────────


class ProvView(BaseModel):
    """The `prov:*` values a package carries, by slot name: `self`, `version`,
    `input:<which>`, `asp:<id>`. Re-cut from the archived PAYLOAD, never
    stored. `conflicts` lists ids whose occurrences differed."""

    values: Dict[str, str]
    occurrences: Dict[str, int] = {}
    conflicts: List[str] = []

    @property
    def stack(self) -> Dict[str, str]:
        return {k: v for k, v in self.values.items() if k in STACK_KEYS or k.startswith("asp:")}

    @property
    def inputs(self) -> Dict[str, str]:
        return {k: v for k, v in self.values.items() if k.startswith("input:")}

    @property
    def asps(self) -> Dict[str, str]:
        return {k[4:]: v for k, v in self.values.items() if k.startswith("asp:")}

    @property
    def cvm_version(self) -> str:
        try:
            return base64.b64decode(self.values.get("version", "")).decode()
        except Exception:
            return ""


def has_prov_events(et: Any) -> bool:
    if not isinstance(et, dict):
        return False
    c, b = et.get("EvidenceT_CONSTRUCTOR"), et.get("EvidenceT_BODY")
    if c == "asp_evt":
        return is_prov_asp(str(b[1].get("ASP_ID", ""))) or has_prov_events(b[2])
    if c == "split_evt":
        return has_prov_events(b[0]) or has_prov_events(b[1])
    if c in ("left_evt", "right_evt"):
        return has_prov_events(b if isinstance(b, dict) else b[0])
    return False


def prov_values(payload: list, session: dict) -> Optional[ProvView]:
    """The provenance view of a package laid out under `session`, or None when
    it carries no `prov:*` event of its own."""
    if not isinstance(payload, list) or len(payload) < 2:
        return None
    raw = payload[0].get("RawEv", [])
    values: Dict[str, str] = {}
    occ: Dict[str, int] = {}
    conflicts: List[str] = []
    for sp in slot_layout(payload[1], session):
        if sp.input or sp.companion or not is_prov_asp(sp.asp) or sp.start >= len(raw):
            continue
        name = prov_slot_name(sp.asp, sp.args)
        occ[name] = occ.get(name, 0) + 1
        if name in values:
            if values[name] != raw[sp.start] and name not in conflicts:
                conflicts.append(name)
        else:
            values[name] = raw[sp.start]
    return ProvView(values=values, occurrences=occ, conflicts=conflicts) if values else None


# ── ledger interface ─────────────────────────────────────────────────────────


class Receipt(BaseModel):
    tx: int
    keys: List[str]
    verified: bool = False  # client-side proof checked (immudb); FileLedger: chain ok


class Ledger(ABC):
    blobs: BlobStore  # the archived packages and inputs this ledger's records point at

    """Append-only; no key is ever written twice."""

    @abstractmethod
    def exists(self, key: str) -> bool: ...

    @abstractmethod
    def get_record(self, key: str) -> Optional[Any]: ...

    @abstractmethod
    def _write_batch(self, records: List[Any]) -> Receipt: ...

    @abstractmethod
    def history(self) -> Iterator[Tuple[int, str, Any]]:
        """Every (tx, key, record) in transaction order."""

    def scan_prefix(self, prefix: str) -> Dict[str, Any]:
        """Latest record per key under `prefix`; backends override with a real scan."""
        out: Dict[str, Any] = {}
        for _tx, key, rec in self.history():
            if key.startswith(prefix):
                out[key] = rec
        return out

    def db_name(self) -> str:
        return "ledger"

    def state(self) -> dict:
        """The backend's current head: `{kind, db, tx_id, tx_hash_hex}`."""
        raise NotImplementedError

    def tx_of(self, key: str) -> Optional[int]:
        return None

    # -- writes ---------------------------------------------------------------

    def commit_bundles(self, bundles: List[BundleRecord]) -> Receipt:
        """One batch for one or more bundles: a live run passes its measurement
        and appraisal together; a later appraisal passes one. `judged_by`
        pointers are added for every appraisal input. Refused when any bundle
        key exists, when an appraisal's input is neither in the ledger nor in
        this batch, or when a golden_provenance ref is unknown."""
        if not bundles:
            raise LedgerError("empty batch")
        keys = [key_for(b) for b in bundles]
        if len(set(keys)) != len(keys):
            raise LedgerError("commit_bundles: duplicate bundle in one batch")
        for b in bundles:
            self._refuse_duplicate(b)
        in_batch = {b.bid for b in bundles}
        pointers: List[JudgedByRecord] = []
        for b in bundles:
            for inp in b.inputs or []:
                if inp.bid not in in_batch and not self.exists(f"bundle/{inp.bid}"):
                    raise LedgerError(f"commit_bundles: input bundle {inp.bid} is not in the ledger")
                pointers.append(JudgedByRecord(bid=inp.bid, appraisal_bid=b.bid, **b.envelope()))
            for g in b.golden_provenance or []:
                if g.ref and not (g.ref.startswith("bundle/") and g.ref[7:] in in_batch) and not self.exists(g.ref):
                    raise LedgerError(f"commit_bundles: golden_provenance ref {g.ref} is not in the ledger")
        try:
            return self._write_batch([*bundles, *pointers])
        except DuplicateNonceError:  # lost a race: classify against what landed first
            for b in bundles:
                self._refuse_duplicate(b)
            raise

    def _refuse_duplicate(self, b: BundleRecord) -> None:
        """A bundle whose key exists: the same package is `AlreadyPublishedError`;
        a different one records a `nonce_reuse` incident and is `NonceReuseError`."""
        existing = self.get_record(f"bundle/{b.bid}")
        if existing is None:
            return
        if not isinstance(existing, BundleRecord):
            raise LedgerError(f"bundle/{b.bid} holds a {existing.kind} record")
        if existing.rawev_sha256 == b.rawev_sha256 and existing.response_sha256 == b.response_sha256:
            raise AlreadyPublishedError(f"bundle {b.bid} is already published (identical package)")
        incident = NonceReuseRecord(
            bid=b.bid,
            existing=ExistingPackage(response_sha256=existing.response_sha256, rawev_sha256=existing.rawev_sha256,
                                     protocol_id=existing.protocol_id, role=existing.role,
                                     appraiser_id=existing.appraiser_id, committer_fp=existing.committer_fp),
            incoming=IncomingPackage(response_sha256=b.response_sha256, rawev_sha256=b.rawev_sha256,
                                     protocol_id=b.protocol_id, role=b.role, blob=b.blob),
            **b.envelope())
        key = self.commit_incident(incident)
        raise NonceReuseError(f"nonce of bundle {b.bid} was already used by a different package: the nonce "
                              f"source on this host is suspect, or this is a replay; recorded as {key}", key)

    def commit_incident(self, incident: NonceReuseRecord) -> str:
        """Record a nonce-reuse incident against an existing bundle; the same
        incident twice is a no-op. Returns the key."""
        key = key_for(incident)
        if not self.exists(f"bundle/{incident.bid}"):
            raise LedgerError(f"commit_incident: bundle {incident.bid} is not in the ledger")
        if not self.exists(key):
            try:
                self._write_batch([incident])
            except DuplicateNonceError:
                pass  # another observer recorded the same incident first
        return key

    def commit_blessing(self, blessing: BlessingRecord) -> Receipt:
        """One blessing per bundle; the bundle must be a measurement bundle of
        the blessing's protocol already in the ledger."""
        rec = self.get_record(f"bundle/{blessing.bundle_bid}")
        if not isinstance(rec, BundleRecord) or rec.role != "measurement":
            raise LedgerError(f"{blessing.bundle_bid} is not a measurement bundle in the ledger")
        if rec.protocol_id != blessing.protocol_id:
            raise LedgerError(f"{blessing.bundle_bid} belongs to protocol {rec.protocol_id}, not {blessing.protocol_id}")
        if self.exists(key_for(blessing)):
            raise LedgerError(f"bundle {blessing.bundle_bid} is already blessed")
        chain = {b.bundle_bid: b for _tx, b in self.blessings(blessing.protocol_id)}
        taken = {old for b in chain.values() for old in b.supersedes}
        for old in blessing.supersedes:
            if old not in chain:
                raise LedgerError(f"supersedes {old}: no blessing of {blessing.protocol_id} for that bundle is in the ledger")
            if old in taken:
                raise LedgerError(f"supersedes {old}: that blessing is already superseded")
        return self._write_batch([blessing])

    # -- reads ----------------------------------------------------------------

    def get(self, bid: str) -> BundleRecord:
        rec = self.get_record(f"bundle/{bid}")
        if not isinstance(rec, BundleRecord):
            raise LedgerError(f"bundle {bid} is not in the ledger")
        return rec

    def blessing_of(self, bundle_bid: str) -> Optional[BlessingRecord]:
        rec = self.get_record(f"blessing/{bundle_bid}")
        return rec if isinstance(rec, BlessingRecord) else None

    def blessings(self, protocol_id: Optional[str] = None) -> List[Tuple[int, BlessingRecord]]:
        """Every blessing (tx, record) in ledger order, optionally of one protocol."""
        hits = self.scan_prefix("blessing/")
        out = [(self.tx_of(k) or 0, r) for k, r in hits.items() if isinstance(r, BlessingRecord)
               and (protocol_id is None or r.protocol_id == protocol_id)]
        return sorted(out, key=lambda p: (p[0], p[1].created_at, p[1].bundle_bid))

    def blessing_heads(self, protocol_id: str) -> List[BlessingRecord]:
        """The blessings of a protocol no other blessing supersedes, in ledger order."""
        found = [b for _tx, b in self.blessings(protocol_id)]
        taken = {old for b in found for old in b.supersedes}
        return [b for b in found if b.bundle_bid not in taken]

    def head_blessing(self, protocol_id: str) -> Optional[BlessingRecord]:
        """The protocol's reference blessing: its one chain head. None when
        unblessed; refused when the chain has forked."""
        heads = self.blessing_heads(protocol_id)
        if len(heads) > 1:
            raise LedgerError(f"the blessing chain of {protocol_id} has forked: {', '.join(h.bundle_bid for h in heads)} "
                              "are all heads; bless a bundle that supersedes them")
        return heads[0] if heads else None

    def superseded_by(self, bundle_bid: str) -> Optional[BlessingRecord]:
        b = self.blessing_of(bundle_bid)
        if b is None:
            return None
        return next((n for _tx, n in self.blessings(b.protocol_id) if bundle_bid in n.supersedes), None)

    def incidents_of(self, bid: str) -> List[NonceReuseRecord]:
        """Every nonce-reuse incident recorded against bundle `bid`."""
        hits = self.scan_prefix(f"nonce_reuse/{bid}/")
        return [r for _k, r in sorted(hits.items()) if isinstance(r, NonceReuseRecord)]

    def appraisals_of(self, bid: str) -> List[BundleRecord]:
        """Every appraisal bundle whose input is `bid`, in ledger order."""
        pointers = self.scan_prefix(f"judged_by/{bid}/")
        out: List[BundleRecord] = []
        for key in sorted(pointers, key=lambda k: (self.tx_of(k) or 0, getattr(pointers[k], "created_at", ""), k)):
            rec = self.get_record(f"bundle/{key.rsplit('/', 1)[1]}")
            if isinstance(rec, BundleRecord):
                out.append(rec)
        return out

    def records(self, kind: Optional[str] = None, protocol_id: Optional[str] = None,
                role: Optional[str] = None) -> Iterator[Any]:
        for _tx, _key, rec in self.history():
            if kind and rec.kind != kind:
                continue
            if protocol_id and getattr(rec, "protocol_id", None) != protocol_id:
                continue
            if role and getattr(rec, "role", None) != role:
                continue
            yield rec

    def bundles(self, protocol_id: Optional[str] = None, role: Optional[str] = None) -> List[BundleRecord]:
        return [r for r in self.records(kind="bundle", protocol_id=protocol_id, role=role)
                if isinstance(r, BundleRecord)]


# ── FileLedger: JSONL hash chain ─────────────────────────────────────────────


class FileLedger(Ledger):
    """Append-only JSONL ledger with a hash chain, in one directory:
    `ledger.jsonl`, `ledger.lock` and `blobs/`. Each line is one transaction
    `{tx, ts, prev, entries:[{key, value, content_sha256}], hash}` with
    `hash = sha256(prev || canonical({tx, ts, entries}))`. One host: writers
    serialize on an advisory flock and re-check keys under it."""

    FILE, LOCK, BLOBS = "ledger.jsonl", "ledger.lock", "blobs"

    def __init__(self, directory: str | Path):
        self.dir = Path(directory)
        self.path = self.dir / self.FILE
        self.blobs = BlobStore(self.dir / self.BLOBS)
        self._txs: List[dict] = []
        self._latest: Dict[str, Tuple[int, dict]] = {}
        self._offset = 0
        self.sync_from: Optional[dict] = None  # set by sync: {db, tx, head} of the source, written as `from`
        self._catch_up(strict=True)

    @staticmethod
    def _tx_hash(prev: str, tx: int, ts: str, entries: List[dict], origin: Optional[dict] = None) -> str:
        body = {"tx": tx, "ts": ts, "entries": entries}
        if origin:
            body["from"] = origin
        return sha256_hex(prev.encode("ascii") + canonical_json(body))

    def _catch_up(self, strict: bool = False) -> None:
        """Index what was appended since the last read. A tail without its
        newline is another writer mid-append (ignored) or a torn file
        (refused when `strict`, as under the write lock)."""
        if not self.path.exists():
            return
        with open(self.path, "rb") as f:
            f.seek(self._offset)
            data = f.read()
        cut = data.rfind(b"\n") + 1
        if cut < len(data):
            if strict:
                raise LedgerIntegrityError(f"{self.path}: torn tail after tx {len(self._txs)}")
            data = data[:cut]
        if not data:
            return
        prev = self._txs[-1]["hash"] if self._txs else GENESIS
        for line in data.decode("utf-8").splitlines():
            if not line.strip():
                continue
            lineno = len(self._txs) + 1
            try:
                tx = json.loads(line)
            except json.JSONDecodeError as e:
                raise LedgerIntegrityError(f"{self.path}:{lineno}: not JSON ({e})")
            expected = self._tx_hash(prev, tx["tx"], tx["ts"], tx["entries"], tx.get("from"))
            if tx.get("prev") != prev or tx.get("hash") != expected:
                raise LedgerIntegrityError(f"{self.path}:{lineno}: chain broken at tx {tx.get('tx')}")
            if tx["tx"] != lineno:
                raise LedgerIntegrityError(f"{self.path}:{lineno}: tx numbering gap at {tx['tx']}")
            for e in tx["entries"]:
                if sha256_hex(e["value"].encode("utf-8")) != e["content_sha256"]:
                    raise LedgerIntegrityError(f"{self.path}:{lineno}: value of {e['key']} does not match its hash")
            self._index(tx)
            prev = tx["hash"]
        self._offset += len(data)

    def _index(self, tx: dict) -> None:
        self._txs.append(tx)
        for e in tx["entries"]:
            self._latest[e["key"]] = (tx["tx"], json.loads(e["value"]))

    def verify_chain(self) -> int:
        """Re-read the whole file and verify every link; returns the tx count."""
        return len(FileLedger(self.dir))

    def exists(self, key: str) -> bool:
        self._catch_up()
        return key in self._latest

    def get_record(self, key: str) -> Optional[LedgerRecord]:
        self._catch_up()
        hit = self._latest.get(key)
        return parse_record(hit[1]) if hit else None

    def tx_of(self, key: str) -> Optional[int]:
        self._catch_up()
        hit = self._latest.get(key)
        return hit[0] if hit else None

    def _write_batch(self, records: List[LedgerRecord]) -> Receipt:
        if not records:
            raise LedgerError("empty batch")
        entries = []
        for rec in records:
            value = rec.canonical().decode("utf-8")
            entries.append({"key": key_for(rec), "value": value, "content_sha256": sha256_hex(value.encode("utf-8"))})
        self.dir.mkdir(parents=True, exist_ok=True)
        with open(self.dir / self.LOCK, "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self._catch_up(strict=True)
            for e in entries:  # the precondition, re-checked under the lock
                if e["key"] in self._latest:
                    exc = DuplicateNonceError if e["key"].startswith("bundle/") else LedgerError
                    raise exc(f"{e['key']} is already in the ledger")
            prev = self._txs[-1]["hash"] if self._txs else GENESIS
            tx_no = len(self._txs) + 1
            ts = utc_now()
            tx = {"tx": tx_no, "ts": ts, "prev": prev, "entries": entries,
                  "hash": self._tx_hash(prev, tx_no, ts, entries, self.sync_from)}
            if self.sync_from:
                tx["from"] = self.sync_from
            line = (json.dumps(tx, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
            with open(self.path, "ab") as f:
                f.write(line)
                f.flush()
                os.fsync(f.fileno())
            self._index(tx)
            self._offset += len(line)
        return Receipt(tx=tx_no, keys=[e["key"] for e in entries], verified=True)

    def history(self) -> Iterator[Tuple[int, str, LedgerRecord]]:
        self._catch_up()
        for tx in self._txs:
            for e in tx["entries"]:
                yield tx["tx"], e["key"], parse_record(json.loads(e["value"]))

    def db_name(self) -> str:
        return self.dir.name

    def state(self) -> dict:
        self._catch_up()
        return {"kind": "file", "db": self.db_name(), "tx_id": len(self._txs),
                "tx_hash_hex": self._txs[-1]["hash"] if self._txs else GENESIS}

    def __len__(self) -> int:
        self._catch_up()
        return len(self._txs)
