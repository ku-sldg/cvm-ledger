"""push and pull between file ledgers over the synthetic CVM."""

import json

import pytest

from cvm_ledger import cli
from cvm_ledger.appraise import appraise, attest
from cvm_ledger.common import LedgerError
from cvm_ledger.config import LedgerConfig
from cvm_ledger.cvm import ProtocolDir
from cvm_ledger.ledger import FileLedger
from cvm_ledger.prov import bless
from cvm_ledger.runs import fetch_package, publish_measurement, run_measurement
from cvm_ledger.sync import everything, open_locator, references, sync, tx_groups

from helpers import FIXTURES, FakeSummarizer, SynthClient, bare_protocol_dir, relabel_target, synth_protocol_dir

TARGETS = [("hashfile", "a_targ", {"filepath": "/a"}), ("hashfile", "b_targ", {"filepath": "/b"})]


@pytest.fixture
def proto(tmp_path) -> ProtocolDir:
    return ProtocolDir.load(synth_protocol_dir(tmp_path / "l1a", TARGETS))


def site(tmp_path, name, appraiser="ap-" + "x" * 8):
    cfg = LedgerConfig(ledger_dir=str(tmp_path / name), state_dir=str(tmp_path / f"{name}-state"),
                       password="unused", appraiser_id=appraiser, verify_key_path="/nonexistent.pem")
    return cfg, FileLedger(cfg.ledger_dir)


def test_push_replays_everything_once_and_is_restartable(tmp_path, proto):
    cfg_a, a = site(tmp_path, "a", "ap-aaaaaaaa")
    summ = FakeSummarizer()
    ref = publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), a, cfg_a, FakeSummarizer())
    bless(a, cfg_a, ref.bid, note="ref")
    m, ap, _ = attest(SynthClient(TARGETS), a, cfg_a, summ, proto)
    assert len(a) == 4
    cfg_c, c = site(tmp_path, "c", "ap-cccccccc")
    rep = sync(a, c)
    assert rep.ok and rep.groups_seen == rep.groups_written == 4 and rep.records_written == 5 and rep.records_skipped == 0
    assert rep.blobs_copied == len(list(c.blobs.root.iterdir())) == len(list(a.blobs.root.iterdir()))  # shared inputs copied once
    assert [k for _tx, k, _r in c.history()] == [k for _tx, k, _r in a.history()]
    assert c.get(m.bid) == m and c.get(ap.bid) == ap and c.head_blessing("l1a").bundle_bid == ref.bid
    assert c.appraisals_of(m.bid) == [ap]
    _rec, payload, session = fetch_package(c, m.bid)  # blobs travelled
    assert payload[0]["RawEv"]
    # synced transactions say where they came from, and the chain covers it
    txs = [json.loads(l) for l in c.path.read_text().splitlines()]
    assert all(t["from"] == {"db": "a", "tx": t["tx"], "head": a.state()["tx_hash_hex"]} for t in txs)
    assert c.verify_chain() == 4
    # again: nothing to do
    rep2 = sync(a, c)
    assert rep2.ok and rep2.groups_written == 0 and rep2.records_skipped == 5 and len(c) == 4
    # a new record on a: only it moves
    m2 = publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), a, cfg_a, FakeSummarizer())
    rep3 = sync(a, c)
    assert rep3.groups_written == 1 and rep3.records_written == 1 and c.get(m2.bid) == m2


def test_pull_takes_the_references_a_site_needs(tmp_path, proto):
    cfg_c, c = site(tmp_path, "c", "ap-cccccccc")
    summ = FakeSummarizer()
    r1 = publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), c, cfg_c, FakeSummarizer())
    bless(c, cfg_c, r1.bid)
    attest(SynthClient(TARGETS), c, cfg_c, summ, proto)  # noise the site does not need
    r2 = publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), c, cfg_c, FakeSummarizer())
    bless(c, cfg_c, r2.bid)  # supersedes r1
    cfg_a, a = site(tmp_path, "a", "ap-aaaaaaaa")
    rep = sync(c, a, references(c, ["l1a"]))
    assert rep.ok and rep.records_written == 4  # two bundles, two blessings: the whole chain
    assert {k.split("/")[0] for _tx, k, _r in a.history()} == {"bundle", "blessing"}
    assert a.head_blessing("l1a").bundle_bid == r2.bid and a.blessing_of(r1.bid) is not None
    # the site can now attest against what it pulled, and push its results back
    m, ap, comps = attest(SynthClient(TARGETS), a, cfg_a, summ, proto)
    assert ap.verdict.passed and ap.golden_provenance[0].ref == f"blessing/{r2.bid}"
    rep = sync(a, c)
    assert rep.ok and rep.records_written == 3 and c.appraisals_of(m.bid)[0].bid == ap.bid
    assert sync(c, a, references(c, ["nothing"])).groups_seen == 0


def test_sync_stops_on_missing_dependencies_and_names_them(tmp_path, proto):
    cfg_a, a = site(tmp_path, "a", "ap-aaaaaaaa")
    ref = publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), a, cfg_a, FakeSummarizer())
    bless(a, cfg_a, ref.bid)
    attest(SynthClient(TARGETS), a, cfg_a, FakeSummarizer(), proto)
    _cfg, c = site(tmp_path, "c")
    rep = sync(a, c, lambda k, r: not k.startswith("blessing/"))
    assert not rep.ok and "golden_provenance ref blessing/" in rep.stopped and "source tx 4" in rep.stopped
    assert rep.groups_written == 2 and c.get(ref.bid) == ref and len(c) == 2  # the replay stopped where it had to
    rep = sync(a, c)  # the blessing arrives; the appraisal can follow
    assert rep.ok and rep.records_skipped == 2 and rep.records_written == 3 and len(c) == 4


def test_a_nonce_reused_across_sites_is_an_incident_in_the_target(tmp_path, proto, monkeypatch):
    monkeypatch.setattr("cvm_ledger.runs.draw_nonce", lambda: bytes(range(32)))
    cfg_a, a = site(tmp_path, "a", "ap-aaaaaaaa")
    cfg_b, b = site(tmp_path, "b", "ap-bbbbbbbb")
    ma = publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), a, cfg_a, FakeSummarizer())
    mb = publish_measurement(run_measurement(SynthClient(TARGETS, drift={"a_targ"}), proto, FakeSummarizer()), b, cfg_b, FakeSummarizer())
    monkeypatch.undo()
    assert ma.bid == mb.bid and ma.rawev_sha256 != mb.rawev_sha256
    _cfg, c = site(tmp_path, "c")
    assert sync(a, c).ok
    rep = sync(b, c)
    assert not rep.ok and "nonce source" in rep.stopped
    inc = c.incidents_of(ma.bid)
    assert len(inc) == 1 and inc[0].existing.appraiser_id == "ap-aaaaaaaa" and inc[0].appraiser_id == "ap-bbbbbbbb"
    assert c.blobs.get(inc[0].incoming.blob) is not None and c.get(ma.bid) == ma
    # the incident itself syncs on, and is not an incident twice
    _cfg, d = site(tmp_path, "d")
    assert sync(c, d).ok and len(d.incidents_of(ma.bid)) == 1
    assert sync(c, d).records_skipped == 2


def test_tx_groups_and_locators(tmp_path, proto):
    cfg_a, a = site(tmp_path, "a")
    ref = publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), a, cfg_a, FakeSummarizer())
    bless(a, cfg_a, ref.bid)
    attest(SynthClient(TARGETS), a, cfg_a, FakeSummarizer(), proto)
    groups = list(tx_groups(a))
    assert [tx for tx, _g in groups] == [1, 2, 3, 4] and [len(g) for _tx, g in groups] == [1, 1, 1, 2]
    led = open_locator(str(tmp_path / "a"), cfg_a)
    assert isinstance(led, FileLedger) and len(led) == 4
    with pytest.raises(LedgerError, match="bad immudb locator"):
        open_locator("immudb:nope", cfg_a)
    with pytest.raises(LedgerError, match="bad immudb locator"):
        open_locator("immudb://host/", cfg_a)


def test_cli_push_and_pull(tmp_path, proto, monkeypatch, capsys):
    cfg_c, c = site(tmp_path, "c", "ap-cccccccc")
    ref = publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), c, cfg_c, FakeSummarizer())
    bless(c, cfg_c, ref.bid)
    monkeypatch.setenv("CVM_LEDGER_DIR", str(tmp_path / "a"))
    monkeypatch.setenv("CVM_LEDGER_STATE_DIR", str(tmp_path / "a-state"))
    monkeypatch.setenv("CVM_LEDGER_IMMUDB_PASSWORD", "unused")
    monkeypatch.setattr(cli, "_client", lambda: SynthClient(TARGETS))
    monkeypatch.setattr(cli, "_summarizer", lambda: FakeSummarizer())
    assert cli.main(["pull", str(tmp_path / "c"), "--protocol", "l1a", "--no-backup"]) == 0
    assert "2 of 2 transactions written, 2 records" in capsys.readouterr().out
    assert cli.main(["attest", proto.path]) == 0
    capsys.readouterr()
    assert cli.main(["push", str(tmp_path / "c"), "--no-backup"]) == 0
    out = capsys.readouterr().out
    assert "2 of 4 transactions written, 3 records, 2 already present" in out
    assert len(c.bundles("l1a")) == 3
    assert cli.main(["push", "immudb:bad", "--no-backup"]) == 2


# ── ingest ───────────────────────────────────────────────────────────────────

from cvm_ledger.sync import Ingest, check_bundle


def test_pull_with_ingest_appraises_merged_measurements_with_the_hosts_own_cvm(tmp_path, proto):
    cfg_c, c = site(tmp_path, "c", "ap-cccccccc")
    ref = publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), c, cfg_c, FakeSummarizer())
    bless(c, cfg_c, ref.bid)
    cfg_a, a = site(tmp_path, "a", "ap-aaaaaaaa")
    assert sync(c, a, references(c, ["l1a"]), ingest=Ingest(SynthClient(TARGETS), FakeSummarizer(), cfg_a)).appraised == 0
    m, ap, _ = attest(SynthClient(TARGETS), a, cfg_a, FakeSummarizer(), proto)
    # C's CVM sees a_targ differently from A's: C's own verdict fails where A's passed
    rep = sync(a, c, ingest=Ingest(SynthClient(TARGETS, drift={"a_targ"}), FakeSummarizer(), cfg_c))
    assert rep.ok and rep.appraised == 1 and rep.appraisals_failed == 1
    assert f"appraised 1 merged measurements locally, 1 failed" in rep.lines()
    js = c.appraisals_of(m.bid)
    assert [j.appraiser_id for j in js] == ["ap-aaaaaaaa", "ap-cccccccc"] and js[0] == ap
    assert js[0].verdict.passed and not js[1].verdict.passed and js[1].verdict.failing[0].targ_id == "a_targ"
    assert js[1].golden_provenance[0].ref == f"blessing/{ref.bid}"
    # again: nothing new to merge, nothing to appraise
    rep = sync(a, c, ingest=Ingest(SynthClient(TARGETS), FakeSummarizer(), cfg_c))
    assert rep.groups_written == 0 and rep.appraised == 0
    # a measurement whose pusher's appraisal is this host's own is not judged twice (push from a to its own backup-like peer)
    cfg_d, d = site(tmp_path, "d", "ap-aaaaaaaa")
    assert sync(a, d, ingest=Ingest(SynthClient(TARGETS), FakeSummarizer(), cfg_d)).appraised == 0
    # no reference on the receiving side: stored, not judged
    cfg_e, e = site(tmp_path, "e", "ap-eeeeeeee")
    rep = sync(a, e, lambda k, r: k.startswith("bundle/") and r.role == "measurement",
               ingest=Ingest(SynthClient(TARGETS), FakeSummarizer(), cfg_e))
    assert rep.ok and rep.appraised == 0 and len(e) == 2


def test_check_bundle_refuses_a_record_that_does_not_describe_its_package(tmp_path, proto):
    cfg, a = site(tmp_path, "a")
    ref = publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), a, cfg, FakeSummarizer())
    bless(a, cfg, ref.bid)
    m, ap, _ = attest(SynthClient(TARGETS), a, cfg, FakeSummarizer(), proto)
    lookup = lambda bid: a.get(bid) if a.exists(f"bundle/{bid}") else None
    check_bundle(m, a, lookup)
    check_bundle(ap, a, lookup, FakeSummarizer())
    for field, value, what in (("rawev_sha256", "0" * 64, "rawev_sha256"), ("rawev_count", 1, "rawev_count"),
                               ("response_sha256", "0" * 64, "response_sha256"), ("role", "appraisal", "not an appraisal package")):
        lie = m.model_copy(update={field: value})
        with pytest.raises(LedgerError, match=what):
            check_bundle(lie, a, lookup)
    with pytest.raises(LedgerError, match="not the bytes of the judged bundle"):  # pointed at the wrong measurement
        check_bundle(ap.model_copy(update={"inputs": [ap.inputs[0].model_copy(update={"bid": ref.bid})]}), a, lookup)
    passed_lie = ap.model_copy(update={"verdict": ap.verdict.model_copy(update={"passed": False})})
    check_bundle(passed_lie, a, lookup)  # without a summarizer the verdict is not read
    with pytest.raises(LedgerError, match="verdict is not what the summarizer reads"):
        check_bundle(passed_lie, a, lookup, FakeSummarizer())


def test_sync_stops_on_a_record_that_lies_about_its_package(tmp_path, proto):
    """A source whose chain is intact but whose record was built to lie: emulate by
    writing a forged record through the file ledger's own commit path."""
    import json
    cfg, a = site(tmp_path, "a")
    m = publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), a, cfg, FakeSummarizer())
    _cfg, forged = site(tmp_path, "forged")
    lie = m.model_copy(update={"rawev_sha256": "f" * 64})
    forged.blobs.put(a.blobs.get(m.blob), m.blob.encoding)
    for ref in m.request.blobs():
        forged.blobs.put(a.blobs.get(ref), ref.encoding)
    forged._write_batch([lie])
    _cfg, c = site(tmp_path, "c")
    rep = sync(forged, c)
    assert not rep.ok and "does not describe its package: rawev_sha256" in rep.stopped and len(c) == 0
    assert sync(forged, c, check=False).ok and len(c) == 1  # a blind copy, as a backup is


def test_a_package_whose_type_is_not_its_terms_is_refused_at_publish_and_at_merge(proto, tmp_path):
    """The evidence type is a function of the term and input evidence: a
    relabelled target is caught by the host's own run and by any merge."""
    from cvm_ledger.bundle_dir import Bundle
    from cvm_ledger.ledger import describe_package
    from cvm_ledger.runs import issued_nonce, ledger_protocol, measurement_record, measurement_request

    class Relabel(SynthClient):
        def run(self, manifest, request):
            resp = super().run(manifest, request)
            relabel_target(resp["PAYLOAD"][1], "a_targ", "z_targ")
            return resp

    with pytest.raises(LedgerError, match="evidence type"):
        run_measurement(Relabel(TARGETS), proto, FakeSummarizer())
    cfg_a = LedgerConfig(ledger_dir=str(tmp_path / "a"), state_dir=str(tmp_path / "sa"), password="unused")
    a = FileLedger(cfg_a.ledger_dir)
    lp = ledger_protocol(proto)
    request = measurement_request(lp)
    bundle = Bundle.of_run(proto.protocol_id, lp.manifest, request, Relabel(TARGETS).run(lp.manifest, request))
    desc = describe_package(bundle.payload, bundle.session)  # the site skips its own check and keys by what it sent
    desc.bid = issued_nonce(request).hex()
    a.commit_bundles([measurement_record(bundle, desc, a, cfg_a)])
    cfg_b = LedgerConfig(ledger_dir=str(tmp_path / "b"), state_dir=str(tmp_path / "sb"), password="unused")
    b = FileLedger(cfg_b.ledger_dir)
    report = sync(a, b, ingest=Ingest(SynthClient(TARGETS), FakeSummarizer(), cfg_b))
    assert not report.ok and "evidence type is not what its term and input evidence yield" in report.stopped
    assert len(b) == 0
