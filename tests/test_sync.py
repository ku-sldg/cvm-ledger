"""push and pull between file ledgers over the synthetic CVM."""

import json
import secrets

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

from helpers import FIXTURES, FakeSummarizer, SynthClient, bare_protocol_dir

TARGETS = [("hashfile", "a_targ", {"filepath": "/a"}), ("hashfile", "b_targ", {"filepath": "/b"})]


@pytest.fixture
def proto(tmp_path) -> ProtocolDir:
    return ProtocolDir.load(bare_protocol_dir(FIXTURES / "temp_control_aadl_slang_l1a", tmp_path / "l1a"))


def site(tmp_path, name, appraiser="ap-" + "x" * 8):
    cfg = LedgerConfig(ledger_dir=str(tmp_path / name), state_dir=str(tmp_path / f"{name}-state"),
                       password="unused", appraiser_id=appraiser, verify_key_path="/nonexistent.pem")
    return cfg, FileLedger(cfg.ledger_dir)


def test_push_replays_everything_once_and_is_restartable(tmp_path, proto):
    cfg_a, a = site(tmp_path, "a", "ap-aaaaaaaa")
    summ = FakeSummarizer()
    ref = publish_measurement(run_measurement(SynthClient(TARGETS), proto), a, cfg_a)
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
    m2 = publish_measurement(run_measurement(SynthClient(TARGETS), proto), a, cfg_a)
    rep3 = sync(a, c)
    assert rep3.groups_written == 1 and rep3.records_written == 1 and c.get(m2.bid) == m2


def test_pull_takes_the_references_a_site_needs(tmp_path, proto):
    cfg_c, c = site(tmp_path, "c", "ap-cccccccc")
    summ = FakeSummarizer()
    r1 = publish_measurement(run_measurement(SynthClient(TARGETS), proto), c, cfg_c)
    bless(c, cfg_c, r1.bid)
    attest(SynthClient(TARGETS), c, cfg_c, summ, proto)  # noise the site does not need
    r2 = publish_measurement(run_measurement(SynthClient(TARGETS), proto), c, cfg_c)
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
    ref = publish_measurement(run_measurement(SynthClient(TARGETS), proto), a, cfg_a)
    bless(a, cfg_a, ref.bid)
    attest(SynthClient(TARGETS), a, cfg_a, FakeSummarizer(), proto)
    _cfg, c = site(tmp_path, "c")
    rep = sync(a, c, lambda k, r: not k.startswith("blessing/"))
    assert not rep.ok and "golden_provenance ref blessing/" in rep.stopped and "source tx 4" in rep.stopped
    assert rep.groups_written == 2 and c.get(ref.bid) == ref and len(c) == 2  # the replay stopped where it had to
    rep = sync(a, c)  # the blessing arrives; the appraisal can follow
    assert rep.ok and rep.records_skipped == 2 and rep.records_written == 3 and len(c) == 4


def test_a_nonce_reused_across_sites_is_an_incident_in_the_target(tmp_path, proto):
    nonce = secrets.token_bytes(32)
    cfg_a, a = site(tmp_path, "a", "ap-aaaaaaaa")
    cfg_b, b = site(tmp_path, "b", "ap-bbbbbbbb")
    ma = publish_measurement(run_measurement(SynthClient(TARGETS, fixed_nonce=nonce), proto), a, cfg_a)
    mb = publish_measurement(run_measurement(SynthClient(TARGETS, fixed_nonce=nonce, drift={"a_targ"}), proto), b, cfg_b)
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
    ref = publish_measurement(run_measurement(SynthClient(TARGETS), proto), a, cfg_a)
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
    ref = publish_measurement(run_measurement(SynthClient(TARGETS), proto), c, cfg_c)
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
