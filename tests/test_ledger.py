"""Ledger core (schema v1): bundle records, package inspection, FileLedger hash chain."""

import base64
import hashlib
import json
import secrets

import pytest
from pydantic import ValidationError

from cvm_ledger.config import load_appraiser_id
from cvm_ledger.ledger import (
    AlreadyPublishedError,
    NonceReuseError,
    NonceReuseRecord,
    BlobStore,
    Location,
    BlessingRecord,
    BlobRef,
    BundleRecord,
    DuplicateNonceError,
    EvidenceLayoutError,
    FileLedger,
    GoldenProvenance,
    InputRef,
    JudgedByRecord,
    LedgerError,
    LedgerIntegrityError,
    LedgerRecord,
    Location,
    NonceInfo,
    SignatureInfo,
    SlotRef,
    Verdict,
    assurance_at_least,
    canonical_json,
    derive_bid,
    describe_package,
    key_for,
    parse_record,
    sha256_hex,
    slot_layout,
)

# ── synthetic Copland evidence ───────────────────────────────────────────────


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def _asp_evt(asp_id, args=None, sub=None, plc="P0"):
    return {"EvidenceT_CONSTRUCTOR": "asp_evt",
            "EvidenceT_BODY": [plc, {"ASP_ID": asp_id, "ASP_ARGS": args or {}},
                               sub or {"EvidenceT_CONSTRUCTOR": "mt_evt"}]}


def _split(l, r):
    return {"EvidenceT_CONSTRUCTOR": "split_evt", "EvidenceT_BODY": [l, r]}


def _types(**kw):
    out = {}
    for name, (fwd, n) in kw.items():
        body = {"FWD": fwd, "_BODY": n}
        if fwd == "EXTEND":
            body["EvInSig"] = "ALL" if name.startswith("sig") else "NONE"
        out[name] = {"FWD": body, "ATTRS": []}
    return out


SESSION = {
    "Session_Plc": "P0", "Plc_Mapping": {}, "PubKey_Mapping": {},
    "Session_Context": {
        "ASP_Types": _types(generate_nonce=("EXTEND", 1), hashfile=("EXTEND", 1),
                            sig=("EXTEND", 1), nonce_appr=("REPLACE", 1),
                            goldenbytes_appr=("REPLACE", 1), sig_appr=("REPLACE", 1)),
        "ASP_Comps": {"generate_nonce": "nonce_appr", "hashfile": "goldenbytes_appr", "sig": "sig_appr"},
    },
}

NONCE = secrets.token_bytes(32)
HASH_A = hashlib.sha256(b"file a").digest()
HASH_B = hashlib.sha256(b"file b").digest()
SIG = b"\x01" * 256


def raw_package(with_sig=True, with_nonce=True):
    """lseq (generate_nonce) (lseq (bseq hashfile hashfile) sig): the nonce is copied into both branches."""
    base = _asp_evt("generate_nonce", {"asp_targid": "nonce_targ", "bytes": 32}) \
        if with_nonce else {"EvidenceT_CONSTRUCTOR": "mt_evt"}
    meas = _split(_asp_evt("hashfile", {"asp_targid": "a_targ", "filepath": "/a"}, base),
                  _asp_evt("hashfile", {"asp_targid": "b_targ", "filepath": "/b"}, base))
    raw = [HASH_A] + ([NONCE] if with_nonce else []) + [HASH_B] + ([NONCE] if with_nonce else [])
    et = meas
    if with_sig:
        et = _asp_evt("sig", {}, meas)
        raw = [SIG] + raw
    return [{"RawEv": [_b64(b) for b in raw]}, et]


def linear_package():
    """lseq (generate_nonce) (lseq hashfile sig): RawEv = [sig, hash_a, nonce]."""
    et = _asp_evt("sig", {}, _asp_evt("hashfile", {"asp_targid": "a_targ"},
                                      _asp_evt("generate_nonce", {"asp_targid": "nonce_targ"})))
    return [{"RawEv": [_b64(SIG), _b64(HASH_A), _b64(NONCE)]}, et]


# ── canonical form and envelope ──────────────────────────────────────────────


def test_canonical_json_is_order_independent_and_compact():
    a = canonical_json({"b": 1, "a": [1, 2], "c": {"y": "ü", "x": None}})
    b = canonical_json({"c": {"x": None, "y": "ü"}, "a": [1, 2], "b": 1})
    assert a == b == '{"a":[1,2],"b":1,"c":{"x":null,"y":"ü"}}'.encode("utf-8")


def test_envelope_uses_schema_alias_omits_none_and_preserves_unknown_fields():
    m = _measurement_bundle()
    d = m.to_dict()
    assert d["schema"] == "cvm-ledger/v1" and "schema_version" not in d
    assert "verdict" not in d and "inputs" not in d and "golden_provenance" not in d
    assert "pybb_version" not in d and d["tool_version"] == ""
    rec = parse_record({**d, "future_field": {"kept": True}})
    assert isinstance(rec, BundleRecord) and rec.to_dict()["future_field"] == {"kept": True}
    assert rec.content_sha256() == sha256_hex(canonical_json(rec.to_dict()))


def test_unknown_kind_parses_as_generic_record():
    rec = parse_record({"schema": "cvm-ledger/v1", "kind": "mystery", "x": 1})
    assert type(rec) is LedgerRecord and rec.kind == "mystery"


# ── bundle records ───────────────────────────────────────────────────────────


def _nonce_info(nonce: bytes) -> NonceInfo:
    return NonceInfo(asp="generate_nonce", b64=_b64(nonce))


def _blob(sha: str = "b" * 64, local: str = "blobs/p.response.json.gz") -> BlobRef:
    return BlobRef(blob_sha256=sha, blob_bytes=10, locations=[Location(store="local", path=local)])


def _measurement_bundle(nonce_bytes: bytes = NONCE, protocol: str = "proto", **kw) -> BundleRecord:
    fields = dict(bid=sha256_hex(nonce_bytes), role="measurement", protocol_id=protocol, response_sha256="r" * 64,
                  blob=_blob(), rawev_count=3, rawev_sha256="h" * 64, nonce=_nonce_info(nonce_bytes),
                  signature=SignatureInfo(asp="sig"), appraiser_id="ap-1")
    fields.update(kw)
    return BundleRecord(**fields)


def _appraisal_bundle(of: BundleRecord, nonce_bytes: bytes = None, passed: bool = True, **kw) -> BundleRecord:
    nonce = nonce_bytes or secrets.token_bytes(32)
    fields = dict(bid=sha256_hex(nonce), role="appraisal", protocol_id=of.protocol_id, response_sha256="q" * 64,
                  blob=_blob("c" * 64, "blobs/p.appraisal.json.gz"), rawev_count=5, rawev_sha256="g" * 64,
                  nonce=_nonce_info(nonce), signature=SignatureInfo(asp="sig"),
                  inputs=[InputRef(bid=of.bid, binding_hash=of.rawev_sha256)],
                  verdict=Verdict(passed=passed, components_total=2),
                  golden_provenance=[GoldenProvenance(source="bundle", ref=f"bundle/{of.bid}", targets=["*"])],
                  appraiser_id="ap-1")
    fields.update(kw)
    return BundleRecord(**fields)


def test_bundle_id_is_the_sha256_of_its_nonce():
    m = _measurement_bundle()
    assert m.bid == sha256_hex(NONCE)
    with pytest.raises(ValidationError, match="sha256 of the nonce"):
        _measurement_bundle(bid="00" * 32)
    with pytest.raises(ValidationError):  # every bundle has a nonce
        _measurement_bundle(nonce=None)


def test_role_invariants():
    m = _measurement_bundle()
    with pytest.raises(ValidationError, match="needs inputs and a verdict"):
        _appraisal_bundle(m, inputs=None)
    with pytest.raises(ValidationError, match="needs inputs and a verdict"):
        _appraisal_bundle(m, verdict=None)
    with pytest.raises(ValidationError, match="carries no verdict"):
        _measurement_bundle(verdict=_appraisal_bundle(m).verdict)
    with pytest.raises(ValidationError, match="carries no verdict"):
        _measurement_bundle(golden_provenance=[GoldenProvenance(source="request")])
    with pytest.raises(ValidationError, match="needs golden_provenance"):
        _appraisal_bundle(m, golden_provenance=None)
    with pytest.raises(ValidationError, match="needs a ref"):
        GoldenProvenance(source="blessing")
    with pytest.raises(ValidationError, match="takes no inputs"):
        _measurement_bundle(inputs=[InputRef(bid="c" * 64)])
    with pytest.raises(ValidationError):  # the provision role is gone
        _measurement_bundle(role="provision")


def test_assurance_and_freshness_are_read_off_the_record():
    m = _measurement_bundle()
    assert m.assurance == "signed+nonce" and m.freshness == "post-hoc"
    assert m.model_copy(update={"signature": None}).assurance == "nonce"
    assert "assurance" not in m.to_dict() and "freshness" not in m.to_dict()
    assert "signature" not in m.model_copy(update={"signature": None}).to_dict()


def test_keys_follow_the_plan():
    m = _measurement_bundle()
    a = _appraisal_bundle(m)
    assert key_for(m) == f"bundle/{m.bid}" and key_for(a) == f"bundle/{a.bid}"
    assert key_for(JudgedByRecord(bid=m.bid, appraisal_bid=a.bid)) == f"judged_by/{m.bid}/{a.bid}"
    assert key_for(BlessingRecord(bundle_bid=m.bid, protocol_id="proto")) == f"blessing/{m.bid}"
    with pytest.raises(LedgerError, match="no key rule"):
        key_for(LedgerRecord(kind="mystery"))


# ── package inspection ───────────────────────────────────────────────────────


def test_slot_layout_follows_extend_prepend_and_split_order():
    spans = slot_layout(linear_package()[1], SESSION)
    assert [(s.asp, s.start, s.count) for s in spans] == [("sig", 0, 1), ("hashfile", 1, 1), ("generate_nonce", 2, 1)]


def test_describe_package_derives_bid_from_the_nonce_slot_and_labels_assurance():
    pkg = linear_package()
    desc = describe_package(pkg, SESSION)
    assert desc.rawev_count == 3
    assert desc.nonce == SlotRef(slot=2, asp="generate_nonce", asp_targid="nonce_targ")
    assert desc.bid == sha256_hex(NONCE) == derive_bid(pkg, SESSION)
    assert desc.nonce_b64 == _b64(NONCE)
    assert desc.signature_ref == SlotRef(slot=0, asp="sig") and desc.signature == SignatureInfo(asp="sig")
    for model in (NonceInfo, SignatureInfo, InputRef):  # positions are reading tools only
        assert not {f for f in model.model_fields if "slot" in f or f == "asp_targid"}, model
    assert desc.assurance == "signed+nonce"
    assert desc.rawev_sha256 == sha256_hex(SIG + HASH_A + NONCE)  # == hashevidence
    assert desc.response_sha256 == sha256_hex(canonical_json(pkg))


def test_slots_by_target_gives_the_goldens_a_reference_supplies():
    pkg = linear_package()
    desc = describe_package(pkg, SESSION)
    assert desc.slots_by_target(pkg[0]["RawEv"]) == {"a_targ": _b64(HASH_A), "nonce_targ": _b64(NONCE)}
    # prov events are keyed by slot name; the unlabelled signature is skipped
    et = _asp_evt("prov:asp", {"asp": "hashfile"}, _asp_evt("sig", {}, _asp_evt("hashfile", {"asp_targid": "a_targ"})))
    pkg = [{"RawEv": [_b64(b"\x02" * 32), _b64(SIG), _b64(HASH_A)]}, et]
    desc = describe_package(pkg, SESSION)
    assert desc.slots_by_target(pkg[0]["RawEv"]) == {"asp:hashfile": _b64(b"\x02" * 32), "a_targ": _b64(HASH_A)}
    # a companion's verdict slot is never a golden
    et = _asp_evt("goldenbytes_appr", {"asp_targid": "a_targ"}, _asp_evt("hashfile", {"asp_targid": "a_targ"}))
    desc = describe_package([{"RawEv": [_b64(b"")]}, et], SESSION)
    assert desc.slots_by_target([_b64(b"")]) == {}


def test_assurance_levels_from_what_is_present():
    et = _asp_evt("sig", {}, _asp_evt("hashfile", {"asp_targid": "a"}))
    d = describe_package([{"RawEv": [_b64(SIG), _b64(HASH_A)]}, et], SESSION)
    assert d.assurance == "signed" and d.bid is None and d.nonce is None
    et = _asp_evt("hashfile", {"asp_targid": "a"}, _asp_evt("generate_nonce", {"asp_targid": "nonce_targ"}))
    d = describe_package([{"RawEv": [_b64(HASH_A), _b64(NONCE)]}, et], SESSION)
    assert d.assurance == "nonce" and d.bid == sha256_hex(NONCE)
    d = describe_package([{"RawEv": [_b64(HASH_A)]}, _asp_evt("hashfile", {"asp_targid": "a"})], SESSION)
    assert d.assurance == "none"
    with pytest.raises(EvidenceLayoutError, match="no generate_nonce"):
        derive_bid([{"RawEv": [_b64(HASH_A)]}, _asp_evt("hashfile", {})], SESSION)
    assert assurance_at_least("signed+nonce", "signed") and not assurance_at_least("nonce", "signed")


def test_split_duplicates_nonce_under_both_branches_is_flagged():
    """`lseq generate_nonce (bseq both_paths ...)` copies the nonce into every
    branch; the measurement term uses `bseq left_path generate_nonce M`."""
    with pytest.raises(EvidenceLayoutError, match="2 nonce events"):
        describe_package(raw_package(), SESSION)


def test_layout_must_account_for_every_slot():
    pkg = linear_package()
    pkg[0]["RawEv"].append(_b64(b"extra"))
    with pytest.raises(EvidenceLayoutError, match="accounts for 3 slots, RawEv has 4"):
        describe_package(pkg, SESSION)


def test_replace_events_consume_their_subtree():
    appraised = _split(
        _asp_evt("sig_appr", {}, _asp_evt("sig", {}, _asp_evt("hashfile", {}))),
        _asp_evt("goldenbytes_appr", {"asp_targid": "a_targ"}, _asp_evt("hashfile", {})))
    d = describe_package([{"RawEv": [_b64(b""), _b64(b"")]}, appraised], SESSION)
    assert [s.asp for s in d.spans] == ["sig_appr", "goldenbytes_appr"]
    assert d.assurance == "none" and d.bid is None


def test_unknown_asp_type_is_a_layout_error():
    with pytest.raises(EvidenceLayoutError, match="not in the session"):
        slot_layout(_asp_evt("mystery_asp", {}), SESSION)


# ── FileLedger ───────────────────────────────────────────────────────────────


def test_commit_bundles_round_trip_pointers_and_duplicate_refusal(tmp_path):
    led = FileLedger(tmp_path / "ledger")
    m = _measurement_bundle()
    a = _appraisal_bundle(m)
    receipt = led.commit_bundles([m, a])
    assert receipt.tx == 1 and receipt.verified
    assert receipt.keys == [key_for(m), key_for(a), f"judged_by/{m.bid}/{a.bid}"]
    assert led.get(m.bid) == m and led.get(a.bid) == a
    assert led.appraisals_of(m.bid) == [a] and led.appraisals_of(a.bid) == []
    assert led.get_record(f"judged_by/{m.bid}/{a.bid}").appraiser_id == "ap-1"
    with pytest.raises(DuplicateNonceError):
        led.commit_bundles([m, a])
    assert len(led) == 1
    m2 = _measurement_bundle(secrets.token_bytes(32))
    with pytest.raises(DuplicateNonceError):  # a reused appraiser nonce
        led.commit_bundles([m2, _appraisal_bundle(m2, base64.b64decode(a.nonce.b64))])
    assert len(led) == 1


def test_commit_bundles_rejects_inconsistent_batches(tmp_path):
    led = FileLedger(tmp_path / "l")
    m = _measurement_bundle()
    with pytest.raises(LedgerError, match="empty"):
        led.commit_bundles([])
    with pytest.raises(LedgerError, match="duplicate bundle in one batch"):
        led.commit_bundles([m, m])
    stranger = _measurement_bundle(secrets.token_bytes(32))
    with pytest.raises(LedgerError, match="is not in the ledger"):
        led.commit_bundles([_appraisal_bundle(stranger)])
    assert len(led) == 0


def test_many_appraisals_over_one_measurement(tmp_path):
    led = FileLedger(tmp_path / "l")
    m = _measurement_bundle()
    live = _appraisal_bundle(m)
    led.commit_bundles([m, live])
    later = _appraisal_bundle(m)
    other = _appraisal_bundle(m, passed=False)
    led.commit_bundles([later])
    led.commit_bundles([other])
    of_m = led.appraisals_of(m.bid)
    assert [a.bid for a in of_m] == [live.bid, later.bid, other.bid]
    assert led.tx_of(f"bundle/{live.bid}") == led.tx_of(f"bundle/{m.bid}") < led.tx_of(f"bundle/{later.bid}")
    assert [a.verdict.passed for a in of_m] == [True, True, False]
    with pytest.raises(LedgerError, match="golden_provenance ref"):
        led.commit_bundles([_appraisal_bundle(m, golden_provenance=[
            GoldenProvenance(source="blessing", ref="blessing/" + "e" * 64, targets=["*"])])])
    assert len(led.bundles(role="appraisal")) == 3 and len(led.bundles(protocol_id="proto", role="measurement")) == 1


def test_blessings_form_a_chain_whose_head_is_the_reference(tmp_path):
    led = FileLedger(tmp_path / "l")
    r1 = _measurement_bundle(secrets.token_bytes(32))
    r2 = _measurement_bundle(secrets.token_bytes(32))
    r3 = _measurement_bundle(secrets.token_bytes(32))
    other = _measurement_bundle(secrets.token_bytes(32), protocol="other")
    led.commit_bundles([r1])
    led.commit_bundles([r2, _appraisal_bundle(r2)])
    led.commit_bundles([r3])
    led.commit_bundles([other])
    assert led.head_blessing("proto") is None
    led.commit_blessing(BlessingRecord(bundle_bid=r1.bid, protocol_id="proto", note="first"))
    assert led.head_blessing("proto").bundle_bid == r1.bid and led.blessing_of(r1.bid).note == "first"
    # a blessing that supersedes the head moves the head; arrival order is not what decides
    led.commit_blessing(BlessingRecord(bundle_bid=r2.bid, protocol_id="proto", supersedes=[r1.bid]))
    assert led.head_blessing("proto").bundle_bid == r2.bid and led.superseded_by(r1.bid).bundle_bid == r2.bid
    assert [b.bundle_bid for _tx, b in led.blessings("proto")] == [r1.bid, r2.bid]
    # a blessing that supersedes nothing beside an existing head is a fork: no reference until resolved
    led.commit_blessing(BlessingRecord(bundle_bid=r3.bid, protocol_id="proto"))
    assert [h.bundle_bid for h in led.blessing_heads("proto")] == [r2.bid, r3.bid]
    with pytest.raises(LedgerError, match="has forked"):
        led.head_blessing("proto")
    led.commit_bundles([r4 := _measurement_bundle(secrets.token_bytes(32))])
    led.commit_blessing(BlessingRecord(bundle_bid=r4.bid, protocol_id="proto", supersedes=[r2.bid, r3.bid]))
    assert led.head_blessing("proto").bundle_bid == r4.bid and led.superseded_by(r4.bid) is None
    assert led.head_blessing("other") is None
    # refusals
    with pytest.raises(LedgerError, match="already blessed"):
        led.commit_blessing(BlessingRecord(bundle_bid=r1.bid, protocol_id="proto"))
    with pytest.raises(LedgerError, match="not a measurement bundle"):
        led.commit_blessing(BlessingRecord(bundle_bid=led.appraisals_of(r2.bid)[0].bid, protocol_id="proto"))
    with pytest.raises(LedgerError, match="belongs to protocol other"):
        led.commit_blessing(BlessingRecord(bundle_bid=other.bid, protocol_id="proto"))
    with pytest.raises(LedgerError, match="not a measurement bundle"):
        led.commit_blessing(BlessingRecord(bundle_bid="f" * 64, protocol_id="proto"))
    r5 = _measurement_bundle(secrets.token_bytes(32))
    led.commit_bundles([r5])
    with pytest.raises(LedgerError, match="already superseded"):
        led.commit_blessing(BlessingRecord(bundle_bid=r5.bid, protocol_id="proto", supersedes=[r1.bid]))
    with pytest.raises(LedgerError, match="no blessing of proto for that bundle"):
        led.commit_blessing(BlessingRecord(bundle_bid=r5.bid, protocol_id="proto", supersedes=[other.bid]))
    assert led.head_blessing("proto").bundle_bid == r4.bid


def test_chain_persists_reloads_and_detects_tampering(tmp_path):
    led = FileLedger(tmp_path / "l")
    path = led.path
    m = _measurement_bundle()
    a = _appraisal_bundle(m)
    led.commit_bundles([m, a])
    led.commit_blessing(BlessingRecord(bundle_bid=m.bid, protocol_id="proto"))
    assert led.verify_chain() == 2

    reloaded = FileLedger(tmp_path / "l")
    assert len(reloaded) == 2 and reloaded.head_blessing("proto").bundle_bid == m.bid
    assert reloaded.tx_of(f"bundle/{m.bid}") == 1 and reloaded.tx_of(f"blessing/{m.bid}") == 2

    lines = path.read_text().splitlines()
    tampered = lines[0].replace('\\"passed\\":true', '\\"passed\\":false')
    assert tampered != lines[0]
    path.write_text("\n".join([tampered] + lines[1:]) + "\n")
    with pytest.raises(LedgerIntegrityError):
        FileLedger(tmp_path / "l")

    path.write_text(lines[1] + "\n")
    with pytest.raises(LedgerIntegrityError):
        FileLedger(tmp_path / "l")


def test_a_reused_nonce_is_recorded_as_an_incident_and_refused(tmp_path):
    led = FileLedger(tmp_path / "l")
    first = _measurement_bundle()
    led.commit_bundles([first])
    # the same package again: nothing happened
    with pytest.raises(AlreadyPublishedError):
        led.commit_bundles([_measurement_bundle()])
    assert len(led) == 1 and led.incidents_of(first.bid) == []
    # a different package under the same nonce: refused, and the event kept
    other = _measurement_bundle(rawev_sha256="x" * 64, response_sha256="y" * 64, appraiser_id="ap-2")
    with pytest.raises(NonceReuseError, match="nonce source on this host is suspect") as ei:
        led.commit_bundles([other])
    key = f"nonce_reuse/{first.bid}/{'x' * 64}"
    assert ei.value.incident_key == key and len(led) == 2
    inc = led.get_record(key)
    assert isinstance(inc, NonceReuseRecord) and inc.appraiser_id == "ap-2"  # the observer is the refused publisher
    assert inc.existing.appraiser_id == "ap-1" and inc.existing.rawev_sha256 == "h" * 64
    assert inc.incoming.rawev_sha256 == "x" * 64 and inc.incoming.blob == other.blob
    assert led.incidents_of(first.bid) == [inc] and led.get(first.bid) == first  # the bundle keyspace is untouched
    with pytest.raises(NonceReuseError):  # the same clash again: no second incident
        led.commit_bundles([other])
    assert len(led) == 2
    third = _measurement_bundle(rawev_sha256="z" * 64, response_sha256="y" * 64)
    with pytest.raises(NonceReuseError):
        led.commit_bundles([third])
    assert len(led.incidents_of(first.bid)) == 2
    with pytest.raises(LedgerError, match="not in the ledger"):
        led.commit_incident(inc.model_copy(update={"bid": "0" * 64}))


def test_two_writers_on_one_file_ledger_chain_correctly(tmp_path):
    a = FileLedger(tmp_path / "l")
    b = FileLedger(tmp_path / "l")  # opened before a writes: its view is stale
    m1, m2 = _measurement_bundle(secrets.token_bytes(32)), _measurement_bundle(secrets.token_bytes(32))
    a.commit_bundles([m1])
    assert b.commit_bundles([m2]).tx == 2  # b caught up under the lock and chained on a's tx
    assert a.exists(f"bundle/{m2.bid}") and len(a) == 2 and len(b) == 2
    with pytest.raises(DuplicateNonceError):  # the precondition holds across instances
        b.commit_bundles([m1])
    assert FileLedger(tmp_path / "l").verify_chain() == 2
    a.commit_blessing(BlessingRecord(bundle_bid=m1.bid, protocol_id="proto"))
    with pytest.raises(LedgerError, match="already in the ledger"):  # a non-bundle key, straight at the write
        b._write_batch([BlessingRecord(bundle_bid=m1.bid, protocol_id="proto")])


def test_a_torn_tail_is_ignored_by_readers_and_refused_by_writers(tmp_path):
    led = FileLedger(tmp_path / "l")
    led.commit_bundles([_measurement_bundle()])
    with open(led.path, "ab") as f:
        f.write(b'{"tx":2,"ts":"')  # a writer died mid-append
    with pytest.raises(LedgerIntegrityError, match="torn tail"):
        FileLedger(tmp_path / "l")
    assert len(led) == 1  # an open reader keeps working on the complete prefix
    with pytest.raises(LedgerIntegrityError, match="torn tail"):
        led.commit_bundles([_measurement_bundle(secrets.token_bytes(32))])


def test_blob_store_is_content_addressed_and_checks_hashes(tmp_path):
    store = BlobStore(tmp_path / "blobs")
    ref = store.put(b"hello", "json")
    assert ref.blob_bytes == 5 and ref.locations == [Location(store="local", path=f"{ref.blob_sha256}.json")]
    assert store.put(b"hello", "json") == ref and len(list((tmp_path / "blobs").iterdir())) == 1
    assert store.get(ref) == b"hello"
    assert BlobStore(tmp_path / "elsewhere").get(ref) is None
    # a location from another store still resolves here, by filename
    moved = ref.model_copy(update={"locations": [Location(store="s3://bucket", path=f"x/{ref.blob_sha256}.json")]})
    assert store.get(moved) == b"hello"
    (tmp_path / "blobs" / f"{ref.blob_sha256}.json").write_bytes(b"hellp")
    with pytest.raises(LedgerIntegrityError):
        store.get(ref)


def test_appraiser_id_is_created_once_and_opaque(tmp_path):
    a = load_appraiser_id(str(tmp_path / "state"))
    b = load_appraiser_id(str(tmp_path / "state"))
    assert a == b and a.startswith("ap-") and len(a) == 11
    assert a not in json.dumps({"host": "adams-mbp"})
