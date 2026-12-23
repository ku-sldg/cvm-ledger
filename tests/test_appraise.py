"""appraise and attest over the synthetic CVM, a FileLedger and the plain walker."""

import base64
import hashlib
import json
import secrets

import pytest

from cvm_ledger import cli
from cvm_ledger.appraise import (
    MISSING_GOLDEN_B64,
    appraisal_evidence,
    appraisal_session,
    appraisal_term,
    appraise,
    attest,
    goldens_of,
    goldens_used,
    injected_goldens,
    inject_goldens,
    interpret,
    publish_appraisal,
    reference,
    run_appraisal,
)
from cvm_ledger.bundle_dir import Bundle
from cvm_ledger.common import DuplicateNonceError, LedgerError, NonceReuseError
from cvm_ledger.config import LedgerConfig
from cvm_ledger.copland import iter_aspc_bodies, nonce_evt
from cvm_ledger.cvm import ProtocolDir
from cvm_ledger.ledger import FileLedger
from cvm_ledger.prov import bless, show
from cvm_ledger.runs import publish_measurement, run_measurement, term_constructors
from cvm_ledger.summarizer import SummaryError, VerifiedSummarizer

from helpers import FIXTURES, FakeSummarizer, SynthClient, bare_protocol_dir, synth_protocol_dir

TARGETS = [("hashfile", "a_targ", {"filepath": "/a"}), ("hashfile", "b_targ", {"filepath": "/b"})]
ALL_KEYS = {"self", "version", "input:manifest", "input:session", "input:term", "input:evidence",
            "asp:hashfile", "a_targ", "b_targ"}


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


@pytest.fixture
def summ() -> FakeSummarizer:
    return FakeSummarizer()


def provision(ledger, config, proto, client=None):
    client = client or SynthClient(TARGETS)
    rec = publish_measurement(run_measurement(client, proto, FakeSummarizer()), ledger, config, FakeSummarizer())
    bless(ledger, config, rec.bid, note="ref")
    return rec


# ── reference and goldens ────────────────────────────────────────────────────


def test_reference_selection(proto, config, ledger):
    with pytest.raises(LedgerError, match="no blessing of l1a"):
        reference(ledger, "l1a")
    r1 = provision(ledger, config, proto)
    assert reference(ledger, "l1a") == (f"blessing/{r1.bid}", r1)
    r2 = publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), ledger, config, FakeSummarizer())
    assert reference(ledger, "l1a", r2.bid) == (f"bundle/{r2.bid}", r2)
    assert reference(ledger, "l1a", f"blessing/{r1.bid}")[0] == f"blessing/{r1.bid}"
    with pytest.raises(LedgerError, match="no blessing at"):
        reference(ledger, "l1a", f"blessing/{r2.bid}")
    with pytest.raises(LedgerError, match="not in the ledger"):
        reference(ledger, "l1a", "0" * 64)
    with pytest.raises(LedgerError, match="of protocol l1a, not other"):
        reference(ledger, "other", r1.bid)
    with pytest.raises(LedgerError, match="no blessing of other"):
        reference(ledger, "other")
    bless(ledger, config, r2.bid)
    assert reference(ledger, "l1a")[1] == r2  # the latest blessing wins


def test_goldens_come_from_the_reference_slots(proto, config, ledger):
    r1 = provision(ledger, config, proto)
    goldens = goldens_of(ledger, r1)
    assert set(goldens) == ALL_KEYS
    assert base64.b64decode(goldens["a_targ"]) == b"a_targ:v1" and base64.b64decode(goldens["version"]) == b"0.6.0-test"


def test_inject_goldens_covers_every_judged_event(proto):
    bundle = run_measurement(SynthClient(TARGETS), proto, FakeSummarizer())
    et = inject_goldens(bundle.payload[1], {"a_targ": "QQ==", "self": "Uw=="})
    seen = {}

    def walk(n):
        c, b = n.get("EvidenceT_CONSTRUCTOR"), n.get("EvidenceT_BODY")
        if c == "asp_evt":
            seen.setdefault(b[1]["ASP_ID"], []).append(b[1].get("ASP_ARGS") or {})
            walk(b[2])
        elif c == "split_evt":
            walk(b[0]); walk(b[1])
    walk(et)
    assert all("golden_b64" not in a for a in seen["sig"]) and "check_nonce" not in seen
    by_targ = {a["asp_targid"]: a["golden_b64"] for a in seen["hashfile"]}
    assert by_targ == {"a_targ": "QQ==", "b_targ": MISSING_GOLDEN_B64}
    assert seen["prov:self"][0]["golden_b64"] == "Uw==" and seen["prov:version"][0]["golden_b64"] == MISSING_GOLDEN_B64
    assert goldens_used(et) == sorted(ALL_KEYS)
    assert goldens_used(bundle.payload[1]) == []
    assert "golden_b64" not in json.dumps(bundle.payload)  # the original is untouched


def test_appraisal_term_shape():
    t = appraisal_term()
    assert term_constructors(t) == {"APPR", "SIG", "ASPC", "asp", "bseq", "lseq", "prov"}  # no nonce ASP
    assert [b["ASP_ID"] for b in iter_aspc_bodies(t)] == ["hashevidence"]
    assert t["TERM_BODY"][0]["TERM_BODY"][1]["TERM_CONSTRUCTOR"] == "prov"  # the appraiser's inputs are signed


def test_appraisal_inputs_are_the_nonce_beside_the_judged_package_under_two_keys():
    own, judged_key = secrets.token_bytes(32), secrets.token_bytes(32)
    payload = [{"RawEv": ["AQ==", "Ag=="]}, {"EvidenceT_CONSTRUCTOR": "mt_evt"}]
    ev = appraisal_evidence(own, payload, {})
    assert ev[0]["RawEv"] == [base64.b64encode(own).decode(), "AQ==", "Ag=="]
    assert ev[1] == {"EvidenceT_CONSTRUCTOR": "split_evt", "EvidenceT_BODY": [nonce_evt(2), {"EvidenceT_CONSTRUCTOR": "mt_evt"}]}
    s = appraisal_session({"Session_Context": {"ASP_Types": {}, "ASP_Comps": {}}}, judged_key, own)
    assert s["Session_Context"]["Nonce_Args"] == {
        "1": {"golden_b64": base64.b64encode(judged_key).decode(), "asp_targid": "nonce_1"},
        "2": {"golden_b64": base64.b64encode(own).decode(), "asp_targid": "nonce_2"}}


# ── appraise ─────────────────────────────────────────────────────────────────


def test_appraise_passes_an_unchanged_measurement(proto, config, ledger, summ):
    r1 = provision(ledger, config, proto)
    client = SynthClient(TARGETS)
    r2 = publish_measurement(run_measurement(client, proto, FakeSummarizer()), ledger, config, FakeSummarizer())
    rec, components = appraise(client, ledger, config, summ, r2.bid)
    assert rec.role == "appraisal" and rec.protocol_id == "l1a" and rec.verdict.passed
    assert rec.verdict.components_total == len(components) == 13  # sig, both nonces, 6 prov, 2 x (prov:asp, hashfile)
    assert {c.targ_id for c in components} == ALL_KEYS | {"nonce_1", "nonce_2", None}  # None: the signature
    assert [c.appr_asp for c in components if c.targ_id in ("nonce_1", "nonce_2")] == ["check_nonce", "check_nonce"]
    judged_raw = b"".join(base64.b64decode(x) for x in ledger.blobs.package(r2)[0]["RawEv"])
    assert rec.inputs == [rec.inputs[0]] and rec.inputs[0].bid == r2.bid
    assert rec.inputs[0].binding_hash == hashlib.sha256(bytes.fromhex(rec.bid) + judged_raw).hexdigest()
    assert rec.golden_provenance[0].source == "blessing" and rec.golden_provenance[0].ref == f"blessing/{r1.bid}"
    assert rec.golden_provenance[0].targets == sorted(ALL_KEYS - {"input:evidence"})
    assert rec.golden_provenance[1].model_dump(exclude_none=True) == {"source": "request", "ref": f"bundle/{r2.bid}", "targets": ["input:evidence"]}
    assert rec.verdict.components_blob is not None and rec.signature.asp == "sig"
    # the request as sent: the appraisal term over the judged package with goldens, under the judged session
    manifest, request = client.requests[-1]
    assert request["TERM"] == appraisal_term() and "check_nonce" in manifest["ASPS"]
    judged_session = client.requests[1][1]["ATTESTATION_SESSION"]
    assert request["ATTESTATION_SESSION"] == appraisal_session(judged_session, bytes.fromhex(r2.bid), bytes.fromhex(rec.bid))
    assert request["EVIDENCE"][1]["EvidenceT_BODY"][0] == nonce_evt(2) and request["EVIDENCE"][0]["RawEv"][0] == base64.b64encode(bytes.fromhex(rec.bid)).decode()
    assert goldens_used(request["EVIDENCE"][1]) == sorted(ALL_KEYS)
    # pointers and views
    assert [a.bid for a in ledger.appraisals_of(r2.bid)] == [rec.bid]
    judged = show(ledger, r2.bid)
    assert judged["judged_by"] == [{"bid": rec.bid, "passed": True, "against": [f"blessing/{r1.bid}"]}]
    shown = show(ledger, rec.bid)
    assert shown["record"]["verdict"]["passed"] and shown["record"]["inputs"][0]["bid"] == r2.bid


def test_appraise_fails_a_drifted_target_and_a_rebuilt_asp(proto, config, ledger, summ):
    provision(ledger, config, proto)
    drifted = SynthClient(TARGETS, drift={"a_targ"})
    r2 = publish_measurement(run_measurement(drifted, proto, FakeSummarizer()), ledger, config, FakeSummarizer())
    rec, components = appraise(drifted, ledger, config, summ, r2.bid)
    assert not rec.verdict.passed
    assert [(f.targ_id, f.appr_asp, f.reason) for f in rec.verdict.failing] == [("a_targ", "goldenbytes_appr", "mismatch")]
    assert show(ledger, r2.bid)["judged_by"][0]["passed"] is False
    rebuilt = SynthClient(TARGETS, drift={"asp:hashfile"})
    r3 = publish_measurement(run_measurement(rebuilt, proto, FakeSummarizer()), ledger, config, FakeSummarizer())
    rec3, _ = appraise(rebuilt, ledger, config, summ, r3.bid)
    assert [f.targ_id for f in rec3.verdict.failing] == ["asp:hashfile"] * 2  # once per dispatch


def test_appraise_refusals(proto, config, ledger, summ):
    client = SynthClient(TARGETS)
    r1 = publish_measurement(run_measurement(client, proto, FakeSummarizer()), ledger, config, FakeSummarizer())
    with pytest.raises(LedgerError, match="no blessing"):
        run_appraisal(client, ledger, r1.bid, summ)
    with pytest.raises(LedgerError, match="its own reference"):
        run_appraisal(client, ledger, r1.bid, summ, against=r1.bid)
    bless(ledger, config, r1.bid)
    r2 = publish_measurement(run_measurement(client, proto, FakeSummarizer()), ledger, config, FakeSummarizer())
    rec, _ = appraise(client, ledger, config, summ, r2.bid)
    with pytest.raises(LedgerError, match="only measurements are appraised"):
        run_appraisal(client, ledger, rec.bid, summ)
    with pytest.raises(LedgerError, match="not in the ledger"):
        run_appraisal(client, ledger, "0" * 64, summ)


def test_a_reference_without_a_target_fails_that_target(proto, config, ledger, summ, tmp_path):
    provision(ledger, config, ProtocolDir.load(synth_protocol_dir(tmp_path / "ref" / "l1a", TARGETS[:1])))
    client = SynthClient(TARGETS)
    r2 = publish_measurement(run_measurement(client, proto, FakeSummarizer()), ledger, config, FakeSummarizer())
    rec, _ = appraise(client, ledger, config, summ, r2.bid)
    # the reference's term is not the judged run's either: its digest is the input:term golden
    assert [(f.targ_id, f.reason) for f in rec.verdict.failing] == [("input:term", "mismatch"), ("b_targ", "mismatch")]
    assert rec.golden_provenance[0].targets == sorted(ALL_KEYS - {"input:evidence"})  # asked for; the reference had no answer


def test_appraise_fails_a_judged_run_under_another_manifest(proto, config, ledger, summ, tmp_path):
    """The input:* goldens are the verified tool's digests of the reference's
    documents (design §15): a run under a changed manifest fails that slot,
    and its own archived request evidence is its input:evidence golden."""
    provision(ledger, config, proto)
    other = synth_protocol_dir(tmp_path / "other" / "l1a", TARGETS)
    manifest = json.loads((other / "manifest.json").read_text())
    manifest["ASPS"].append("extra_asp")
    (other / "manifest.json").write_text(json.dumps(manifest))
    client = SynthClient(TARGETS)
    r2 = publish_measurement(run_measurement(client, ProtocolDir.load(other), FakeSummarizer()), ledger, config, FakeSummarizer())
    rec, components = appraise(client, ledger, config, summ, r2.bid)
    assert [(f.targ_id, f.reason) for f in rec.verdict.failing] == [("input:manifest", "mismatch")]
    assert all(c.passed for c in components if c.targ_id in ("input:session", "input:term", "input:evidence"))
    _manifest, request = client.requests[-1]
    goldens = injected_goldens(request["EVIDENCE"][1])
    assert goldens["input:evidence"] == summ.prov_digests({}, {}, {}, ledger.blobs.request_input(r2, "evidence"))["evidence"]


def test_a_broken_nonce_source_is_an_incident_and_taints_the_reference(proto, config, ledger, summ, monkeypatch):
    monkeypatch.setattr("cvm_ledger.runs.draw_nonce", lambda: bytes(range(32)))  # this host's nonce source is stuck
    r1 = publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), ledger, config, FakeSummarizer())
    bless(ledger, config, r1.bid)
    with pytest.raises(NonceReuseError, match="replay") as ei:  # a legitimately different measurement, same nonce
        publish_measurement(run_measurement(SynthClient(TARGETS, drift={"a_targ"}), proto, FakeSummarizer()), ledger, config, FakeSummarizer())
    monkeypatch.undo()
    inc = ledger.incidents_of(r1.bid)
    assert len(inc) == 1 and ei.value.incident_key == f"nonce_reuse/{r1.bid}/{inc[0].incoming.rawev_sha256}"
    assert inc[0].existing.appraiser_id == "ap-test"
    assert ledger.blobs.get(inc[0].incoming.blob) is not None  # the refused package is archived
    assert show(ledger, r1.bid)["incidents"][0]["kind"] == "nonce_reuse"
    # the tainted bundle no longer serves as the reference
    r2 = publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), ledger, config, FakeSummarizer())
    with pytest.raises(LedgerError, match="nonce-reuse incident"):
        appraise(SynthClient(TARGETS), ledger, config, summ, r2.bid)
    with pytest.raises(LedgerError, match="nonce-reuse incident"):
        appraise(SynthClient(TARGETS), ledger, config, summ, r2.bid, against=r1.bid)


# ── appraisal bundle dirs ────────────────────────────────────────────────────


def test_appraisal_bundle_dir_round_trips_through_publish(proto, config, ledger, summ, tmp_path):
    r1 = provision(ledger, config, proto)
    client = SynthClient(TARGETS, drift={"b_targ"})
    r2 = publish_measurement(run_measurement(client, proto, FakeSummarizer()), ledger, config, FakeSummarizer())
    bundle = run_appraisal(client, ledger, r2.bid, summ, against=r1.bid)
    assert bundle.meta.role == "appraisal" and bundle.meta.judged == r2.bid and [g.ref for g in bundle.meta.against] == [f"bundle/{r1.bid}", f"bundle/{r2.bid}"]
    components = interpret(bundle, summ)
    assert [c.targ_id for c in components if not c.passed] == ["b_targ"]
    assert len(ledger) == 3  # nothing published yet
    bundle.write(tmp_path / "ad")
    assert sorted(p.name for p in (tmp_path / "ad").iterdir()) == ["bundle.json", "manifest.json", "request.json", "response.json"]
    rec, comps = publish_appraisal(Bundle.load(tmp_path / "ad"), ledger, config, summ)
    assert not rec.verdict.passed and rec.golden_provenance[0] .source == "bundle" and rec.inputs[0].bid == r2.bid
    with pytest.raises(DuplicateNonceError):
        publish_appraisal(Bundle.load(tmp_path / "ad"), ledger, config, summ)
    # tampered: the dir claims to have judged another bundle
    meta = json.loads((tmp_path / "ad" / "bundle.json").read_text())
    meta["judged"] = r1.bid
    (tmp_path / "ad" / "bundle.json").write_text(json.dumps(meta))
    with pytest.raises(LedgerError, match="request goldens are those of the bundle it judged"):
        publish_appraisal(Bundle.load(tmp_path / "ad"), ledger, config, summ)
    meta["judged"], real = r2.bid, meta["against"][0]["ref"]
    meta["against"][0]["ref"] = "bundle/" + "0" * 64
    (tmp_path / "ad" / "bundle.json").write_text(json.dumps(meta))
    with pytest.raises(LedgerError, match="reference bundle/0+ is not in the ledger"):
        publish_appraisal(Bundle.load(tmp_path / "ad"), ledger, config, summ)
    # tampered: the provenance leaves out a golden the request carries
    meta["against"][0]["ref"] = real
    meta["against"][0]["targets"].remove("b_targ")
    (tmp_path / "ad" / "bundle.json").write_text(json.dumps(meta))
    with pytest.raises(LedgerError, match="does not cover the goldens"):
        publish_appraisal(Bundle.load(tmp_path / "ad"), ledger, config, summ)


def test_publish_refuses_an_appraisal_whose_judged_bundle_is_elsewhere(proto, config, ledger, summ, tmp_path):
    r1 = provision(ledger, config, proto)
    client = SynthClient(TARGETS)
    r2 = publish_measurement(run_measurement(client, proto, FakeSummarizer()), ledger, config, FakeSummarizer())
    bundle = run_appraisal(client, ledger, r2.bid, summ)
    other = FileLedger(tmp_path / "other")
    with pytest.raises(LedgerError, match="not in the ledger"):
        publish_appraisal(bundle, other, config, summ)


def test_verified_summarizer_fails_closed_without_the_binary(proto, config, ledger):
    r1 = provision(ledger, config, proto)
    client = SynthClient(TARGETS)
    r2 = publish_measurement(run_measurement(client, proto, FakeSummarizer()), ledger, config, FakeSummarizer())
    missing = VerifiedSummarizer("/nonexistent/copland_evidence_tools")
    with pytest.raises(LedgerError, match="input goldens: .*not found"):  # the input goldens need the tool before the run
        run_appraisal(client, ledger, r2.bid, missing)
    bundle = run_appraisal(client, ledger, r2.bid, FakeSummarizer())
    with pytest.raises(SummaryError, match="not found"):
        interpret(bundle, missing)
    with pytest.raises(LedgerError, match="role is measurement"):
        interpret(run_measurement(client, proto, FakeSummarizer()), FakeSummarizer())


# ── attest ───────────────────────────────────────────────────────────────────


def test_attest_publishes_both_bundles(proto, config, ledger, summ):
    r1 = provision(ledger, config, proto)
    client = SynthClient(TARGETS)
    m, a, components = attest(client, ledger, config, summ, proto)
    assert m.role == "measurement" and a.role == "appraisal" and a.inputs[0].bid == m.bid
    assert a.verdict.passed and len(ledger) == 4  # transactions: reference, blessing, measurement, appraisal batch
    assert ledger.get(m.bid) == m and ledger.appraisals_of(m.bid)[0].bid == a.bid
    m2, a2, _ = attest(SynthClient(TARGETS, drift={"a_targ"}), ledger, config, summ, proto, against=r1.bid)
    assert not a2.verdict.passed and a2.golden_provenance[0].ref == f"bundle/{r1.bid}"


def test_attest_without_a_reference_keeps_the_measurement(proto, config, ledger, summ):
    client = SynthClient(TARGETS)
    with pytest.raises(LedgerError, match="no blessing"):
        attest(client, ledger, config, summ, proto)
    bundles = ledger.bundles("l1a")
    assert len(bundles) == 1 and bundles[0].role == "measurement"


# ── the CLI over the synthetic CVM ───────────────────────────────────────────


@pytest.fixture
def cli_env(tmp_path, monkeypatch, proto, summ):
    monkeypatch.setenv("CVM_LEDGER_DIR", str(tmp_path / "ledger"))
    monkeypatch.setenv("CVM_LEDGER_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("CVM_LEDGER_IMMUDB_PASSWORD", "unused")
    client = SynthClient(TARGETS)
    monkeypatch.setattr(cli, "_client", lambda: client)
    monkeypatch.setattr(cli, "_summarizer", lambda: summ)
    return {"proto": proto.path, "client": client, "tmp": tmp_path}


def test_cli_attest_and_appraise(cli_env, capsys):
    proto = cli_env["proto"]
    assert cli.main(["attest", proto]) == 2
    assert "no blessing" in capsys.readouterr().err
    assert cli.main(["provision", proto]) == 0
    ref = capsys.readouterr().out.strip()
    assert cli.main(["attest", proto]) == 0
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 3 and out[2].startswith("verdict: pass (13 components)")
    mbid = out[0]
    assert cli.main(["appraise", mbid, "--against", ref]) == 0
    assert capsys.readouterr().out.splitlines()[1] == "verdict: pass (13 components)"
    # drift: the next measurement fails its appraisal with exit 1
    cli_env["client"].drift = {"a_targ"}
    assert cli.main(["attest", proto]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[2] == "verdict: FAIL (1 of 13 components)" and out[3] == "  a_targ: goldenbytes_appr: mismatch"
    # --no-publish writes the dir and still reports the verdict
    bd = cli_env["tmp"] / "ad"
    assert cli.main(["appraise", out[0], "--no-publish", "-o", str(bd)]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == str(bd) and lines[1].startswith("verdict: FAIL")
    assert cli.main(["publish", str(bd)]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert len(lines[0]) == 64 and lines[1].startswith("verdict: FAIL")
    assert cli.main(["publish", str(bd)]) == 2
    assert cli.main(["show", lines[0]]) == 0
    assert json.loads(capsys.readouterr().out)["record"]["verdict"]["passed"] is False
