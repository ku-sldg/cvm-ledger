"""measure, publish, bless, show over a synthetic CVM and a FileLedger."""

import base64
import json
from pathlib import Path

import pytest

from cvm_ledger.bundle_dir import Bundle, BundleMeta
from cvm_ledger.common import DuplicateNonceError, LedgerError
from cvm_ledger.config import LedgerConfig
from cvm_ledger.copland import bare_term, iter_aspc_bodies
from cvm_ledger.cvm import ProtocolDir
from cvm_ledger.copland import nonce_evt
from cvm_ledger.ledger import GoldenProvenance, FileLedger, sha256_hex
from cvm_ledger.prov import bless, prov_view_of, show
from cvm_ledger.summarizer import SummaryError
from cvm_ledger.runs import (
    CPY,
    LEDGER_ASPS,
    check_bare,
    fetch_package,
    issued_nonce,
    ledger_protocol,
    measurement_term,
    publish_measurement,
    run_measurement,
    term_constructors,
)

from helpers import FIXTURES, FakeSummarizer, SynthClient, bare_protocol_dir, synth_protocol_dir

TARGETS = [("hashfile", "a_targ", {"filepath": "/a"}), ("hashfile", "b_targ", {"filepath": "/b"})]


@pytest.fixture
def proto(tmp_path) -> ProtocolDir:
    return ProtocolDir.load(synth_protocol_dir(tmp_path / "l1a", TARGETS))


@pytest.fixture
def config(tmp_path) -> LedgerConfig:
    return LedgerConfig(ledger_dir=str(tmp_path / "ledger"), state_dir=str(tmp_path / "state"),
                        password="unused", appraiser_id="ap-test", verify_key_path="/nonexistent.pem")


@pytest.fixture
def ledger(config) -> FileLedger:
    return FileLedger(config.ledger_dir)


# ── terms ────────────────────────────────────────────────────────────────────


def test_bare_term_strips_sig_appr_and_prov():
    legacy = json.loads((FIXTURES / "temp_control_aadl_slang_l1a" / "term.json").read_text())
    assert {"SIG", "APPR"} <= term_constructors(legacy)
    bare = bare_term(legacy)
    assert not (term_constructors(bare) & {"SIG", "APPR", "prov"})
    assert len(list(iter_aspc_bodies(bare))) == 4
    assert bare_term({"TERM_CONSTRUCTOR": "asp", "TERM_BODY": {"ASP_CONSTRUCTOR": "SIG"}}) is None
    wrapped = {"TERM_CONSTRUCTOR": "prov", "TERM_BODY": bare}
    assert bare_term(wrapped) == bare


def test_measurement_term_wraps_the_bare_term(proto):
    t = measurement_term(proto)
    assert t["TERM_CONSTRUCTOR"] == "lseq" and t["TERM_BODY"][1]["TERM_BODY"]["ASP_CONSTRUCTOR"] == "SIG"
    split = t["TERM_BODY"][0]
    assert split["TERM_CONSTRUCTOR"] == "bseq" and split["TERM_BODY"][0] == "left_path"
    assert split["TERM_BODY"][1] == CPY  # the issued nonce passes through on the left
    inner = split["TERM_BODY"][2]
    assert inner["TERM_CONSTRUCTOR"] == "prov"
    bodies = list(iter_aspc_bodies(inner["TERM_BODY"]))
    assert len(bodies) == len(TARGETS) and all(set(b) == {"ASP_ID", "ASP_ARGS"} for b in bodies)
    assert all("golden_b64" not in b["ASP_ARGS"] and b["ASP_ARGS"]["asp_targid"] for b in bodies)


def test_a_term_with_sig_or_appr_is_refused(tmp_path):
    legacy = ProtocolDir.load(FIXTURES / "temp_control_aadl_slang_l1a")
    with pytest.raises(LedgerError, match="carries APPR, SIG"):
        measurement_term(legacy)
    with pytest.raises(LedgerError, match="carries prov;"):
        check_bare({"TERM_CONSTRUCTOR": "prov", "TERM_BODY": bare_term(legacy.term)})


def test_ledger_protocol_adds_the_ledger_asps_without_touching_the_dir(proto):
    lp = ledger_protocol(proto)
    assert set(LEDGER_ASPS) <= set(lp.manifest["ASPS"]) and "check_nonce" in lp.manifest["ASPS"]
    assert "prov:self" not in lp.manifest["ASPS"]
    comps = lp.session["Session_Context"]["ASP_Comps"]
    assert comps["prov:self"] == "goldenbytes_appr" and comps["hashfile"] == "goldenbytes_appr" and "check_nonce" not in comps
    assert lp.session["Session_Context"]["ASP_Types"]["check_nonce"]["FWD"] == {"FWD": "EXTEND", "_BODY": 1, "EvInSig": "ALL"}
    assert "check_nonce" not in proto.session["Session_Context"]["ASP_Types"]
    on_disk = json.loads((Path(proto.path) / "manifest.json").read_text())
    assert "check_nonce" not in on_disk["ASPS"]


# ── bundle directories ───────────────────────────────────────────────────────


def test_bundle_dir_round_trips_and_validates(tmp_path):
    b = Bundle.of_run("proto", {"ASPS": []}, {"TERM": {}, "ATTESTATION_SESSION": {}, "EVIDENCE": []},
                      {"TYPE": "RESPONSE", "ACTION": "RUN", "SUCCESS": True, "PAYLOAD": [{"RawEv": []}, {}]})
    assert b.meta.role == "measurement" and b.meta.tool_version and b.meta.measured_at.endswith("Z")
    out = b.write(tmp_path / "bd")
    assert sorted(p.name for p in out.iterdir()) == ["bundle.json", "manifest.json", "request.json", "response.json"]
    again = Bundle.load(out)
    assert again.model_dump(exclude={"path"}) == b.model_dump(exclude={"path"}) and again.path == str(out)
    (out / "response.json").unlink()
    with pytest.raises(LedgerError, match="missing response.json"):
        Bundle.load(out)
    with pytest.raises(ValueError, match="names the bid it judged"):
        BundleMeta(protocol_id="p", measured_at="t", role="appraisal")
    with pytest.raises(ValueError, match="no judged"):
        BundleMeta(protocol_id="p", measured_at="t", judged="x" * 64)
    failed = Bundle.of_run("proto", {}, {"ATTESTATION_SESSION": {}}, {"SUCCESS": False, "PAYLOAD": "boom"})
    with pytest.raises(LedgerError, match="no package"):
        failed.payload


def test_nested_appraisal_dir_loads_and_writes(tmp_path):
    m = Bundle.of_run("proto", {}, {"ATTESTATION_SESSION": {}}, {"SUCCESS": True, "PAYLOAD": [{"RawEv": []}, {}]})
    m.appraisal = Bundle.of_run("proto", {}, {"ATTESTATION_SESSION": {}}, {"SUCCESS": True, "PAYLOAD": [{"RawEv": []}, {}]},
                                role="appraisal", judged="a" * 64, against=[GoldenProvenance(source="bundle", ref="bundle/" + "b" * 64)])
    m.write(tmp_path / "bd")
    again = Bundle.load(tmp_path / "bd")
    assert again.appraisal is not None and again.appraisal.meta.judged == "a" * 64
    assert again.appraisal.path == str(tmp_path / "bd" / "appraisal")
    (tmp_path / "bd" / "appraisal" / "bundle.json").write_text(json.dumps({"protocol_id": "proto", "measured_at": "t"}))
    with pytest.raises(LedgerError, match="not an appraisal bundle"):
        Bundle.load(tmp_path / "bd")


# ── measure and publish ──────────────────────────────────────────────────────


def test_run_measurement_sends_the_wrapped_request_and_describes(proto):
    client = SynthClient(TARGETS)
    bundle = run_measurement(client, proto, FakeSummarizer())
    manifest, request = client.requests[0]
    assert bundle.manifest == manifest and bundle.request == request and "check_nonce" in manifest["ASPS"]
    assert request["TERM"] == measurement_term(proto) and request["EVIDENCE"][1] == nonce_evt(1)
    assert len(base64.b64decode(request["EVIDENCE"][0]["RawEv"][0])) == 32 and "Nonce_Args" not in request["ATTESTATION_SESSION"]["Session_Context"]
    assert request["ATTESTATION_SESSION"]["Session_Context"]["ASP_Comps"]["prov:asp"] == "goldenbytes_appr"
    assert bundle.meta.protocol_id == "l1a" and bundle.meta.role == "measurement" and bundle.path is None


def test_publish_measurement_archives_and_commits(proto, config, ledger):
    client = SynthClient(TARGETS)
    bundle = run_measurement(client, proto, FakeSummarizer())
    rec = publish_measurement(bundle, ledger, config, FakeSummarizer())
    assert rec.bid == issued_nonce(client.requests[0][1]).hex() and rec.role == "measurement" and rec.protocol_id == "l1a"
    assert rec.signature.asp == "sig"
    assert rec.appraiser_id == "ap-test" and rec.committer_fp == "" and rec.tool_version
    assert ledger.get(rec.bid) == rec and ledger.tx_of(f"bundle/{rec.bid}") == 1
    # the package and the four inputs are archived content-addressed and resolve back
    stored, payload, session = fetch_package(ledger, rec.bid)
    assert payload == bundle.payload and session == bundle.session
    for which in ("manifest", "session", "term", "evidence"):
        ref = rec.request[which]
        assert ref.encoding == "json" and ref.locations[0].path.endswith(f"{ref.blob_sha256}.json")
    assert rec.request.term.blob_sha256 == sha256_hex(json.dumps(bundle.request["TERM"], sort_keys=True, separators=(",", ":")).encode())
    # the same package again: refused, nothing written
    with pytest.raises(DuplicateNonceError):
        publish_measurement(bundle, ledger, config, FakeSummarizer())
    assert len(ledger) == 1
    # a fresh run is a new bid
    rec2 = publish_measurement(run_measurement(client, proto, FakeSummarizer()), ledger, config, FakeSummarizer())
    assert rec2.bid != rec.bid and len(ledger) == 2


def test_a_moved_ledger_tree_still_resolves_its_blobs(proto, config, ledger, tmp_path):
    import shutil
    from cvm_ledger.prov import prov_view_of
    rec = publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), ledger, config, FakeSummarizer())
    assert rec.blob.locations[0].path == f"{rec.blob.blob_sha256}.json.gz"  # a filename, not a path
    assert "/" not in rec.request.session.locations[0].path
    shutil.copytree(ledger.dir, tmp_path / "moved")
    moved = FileLedger(tmp_path / "moved")
    _r, payload, session = fetch_package(moved, rec.bid)
    assert payload[0]["RawEv"] and prov_view_of(moved, rec.bid).cvm_version == "0.6.0-test"
    shutil.rmtree(tmp_path / "moved" / "blobs")
    with pytest.raises(LedgerError, match="not in this ledger's blob store"):
        fetch_package(FileLedger(tmp_path / "moved"), rec.bid)


def test_publish_round_trips_through_a_bundle_dir(proto, config, ledger, tmp_path):
    bundle = run_measurement(SynthClient(TARGETS), proto, FakeSummarizer())
    bundle.write(tmp_path / "bd")
    rec = publish_measurement(Bundle.load(tmp_path / "bd"), ledger, config, FakeSummarizer())
    assert ledger.get(rec.bid).response_sha256 == rec.response_sha256
    with pytest.raises(LedgerError, match="role is appraisal"):
        publish_measurement(Bundle.of_run("p", {}, {}, {}, role="appraisal", judged="a" * 64, against=[GoldenProvenance(source="bundle", ref="bundle/" + "b" * 64)]), ledger, config, FakeSummarizer())


def test_an_unsigned_package_never_publishes(proto, config, ledger):
    """The convention: every bundle is signed and nonced; there is no exception setting."""
    with pytest.raises(LedgerError, match="no signature event: every bundle is signed"):
        run_measurement(SynthClient(TARGETS, signed=False), proto, FakeSummarizer())  # refused as it comes off the CVM
    assert len(ledger) == 0


def test_a_package_keyed_by_another_nonce_never_publishes(proto, config, ledger):
    """The key is the nonce the request issued, read back out of the package
    by the verified extractor: a CVM that answers with any other nonce, or
    that keys the wrong slot, is refused."""
    class OtherNonce(SynthClient):
        def run(self, manifest, request):
            resp = super().run(manifest, request)
            resp["PAYLOAD"][0]["RawEv"][1] = base64.b64encode(bytes(32)).decode()  # slot 1 = nonce_evt 1 under sig
            return resp
    with pytest.raises(LedgerError, match="not the one its request issued"):
        run_measurement(OtherNonce(TARGETS), proto, FakeSummarizer())

    class WrongSlot(FakeSummarizer):
        def nonce_slot(self, payload, session):
            return 2, super().nonce_slot(payload, session)[1]
    with pytest.raises(LedgerError, match="keyed by nonce_evt 2, not nonce_evt 1"):
        run_measurement(SynthClient(TARGETS), proto, WrongSlot())

    class NoSlot(FakeSummarizer):
        def nonce_slot(self, payload, session):
            raise SummaryError("nonce_slot refused the evidence: shape")
    with pytest.raises(LedgerError, match="no nonce slot"):
        run_measurement(SynthClient(TARGETS), proto, NoSlot())
    assert len(ledger) == 0


# ── bless and show ───────────────────────────────────────────────────────────


def test_bless_needs_a_measurement_with_provenance(proto, config, ledger):
    r1 = publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), ledger, config, FakeSummarizer())
    assert set(prov_view_of(ledger, r1.bid).asps) == {"hashfile"}  # cpy dispatches nothing: no prov:asp row
    assert prov_view_of(ledger, r1.bid).cvm_version == "0.6.0-test"
    b = bless(ledger, config, r1.bid, note="first")
    assert b.protocol_id == "l1a" and b.appraiser_id == "ap-test" and ledger.head_blessing("l1a").bundle_bid == r1.bid
    with pytest.raises(LedgerError, match="already blessed"):
        bless(ledger, config, r1.bid)
    # the next blessing supersedes the head by default; a named supersedes resolves a fork
    r1b = publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), ledger, config, FakeSummarizer())
    b2 = bless(ledger, config, r1b.bid)
    assert b2.supersedes == [r1.bid] and ledger.head_blessing("l1a").bundle_bid == r1b.bid
    assert show(ledger, r1.bid)["superseded_by"] == r1b.bid and show(ledger, r1b.bid)["superseded_by"] is None
    r1c = publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), ledger, config, FakeSummarizer())
    bless(ledger, config, r1c.bid, supersedes=[])  # a fork, deliberately
    with pytest.raises(LedgerError, match="has forked"):
        bless(ledger, config, publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), ledger, config, FakeSummarizer()).bid)
    r1d = publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), ledger, config, FakeSummarizer())
    bless(ledger, config, r1d.bid, supersedes=[r1b.bid, r1c.bid])
    assert ledger.head_blessing("l1a").bundle_bid == r1d.bid
    with pytest.raises(LedgerError, match="evidence type"):  # a package without the term's prov events is ill-typed
        run_measurement(SynthClient(TARGETS, prov=False), proto, FakeSummarizer())
    with pytest.raises(LedgerError, match="not in the ledger"):
        bless(ledger, config, "0" * 64)


def test_show_reads_the_record_and_what_is_derived(proto, config, ledger):
    r1 = publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), ledger, config, FakeSummarizer())
    out = show(ledger, r1.bid)
    assert out["key"] == f"bundle/{r1.bid}" and out["record"]["schema"] == "cvm-ledger/v1"
    assert "assurance" not in out and "freshness" not in out
    assert out["blessed"] is None and out["judged_by"] == []
    assert out["prov"]["cvm_version"] == "0.6.0-test" and set(out["prov"]["values"]) >= {"self", "version", "input:term", "asp:hashfile"}
    bless(ledger, config, r1.bid, note="ref")
    assert show(ledger, r1.bid)["blessed"]["note"] == "ref"
    json.dumps(out)  # printable


def test_an_ill_typed_protocol_term_is_refused_before_the_cvm_runs(tmp_path):
    """The CVM runs any term; the type system refuses an EXTEND/InNone ASP
    over non-empty evidence. The ledger asks first, so no run is spent."""
    from cvm_ledger.summarizer import IllTypedTerm
    proto = ProtocolDir.load(synth_protocol_dir(tmp_path / "l1a", TARGETS, seq="lseq"))
    client = SynthClient(TARGETS)
    with pytest.raises(IllTypedTerm, match="no evidence type under its session"):
        run_measurement(client, proto, FakeSummarizer())
    assert client.requests == []
