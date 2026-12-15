"""ImmudbLedger against an ephemeral immudb server (fixture `immudb_server`;
skipped when the `immudb` binary is absent)."""

import secrets

import pytest

from cvm_ledger.config import LedgerConfig
from cvm_ledger.ledger import BlessingRecord, DuplicateNonceError, LedgerError
from cvm_ledger.ledger_immudb import ImmudbLedger, open_ledger

from test_ledger import _appraisal_bundle, _measurement_bundle

pytestmark = pytest.mark.ledger


@pytest.fixture
def ledger(immudb_server, tmp_path) -> ImmudbLedger:
    cfg = LedgerConfig(host=immudb_server["host"], port=immudb_server["port"], db=immudb_server["db"],
                       user=immudb_server["user"], password=immudb_server["password"],
                       state_dir=str(tmp_path / "state"), appraiser_id="ap-immu")
    return ImmudbLedger(cfg)


def _pair():
    m = _measurement_bundle(secrets.token_bytes(32))
    return m, _appraisal_bundle(m)


def test_commit_bundles_round_trip_with_verified_reads(ledger):
    m, a = _pair()
    receipt = ledger.commit_bundles([m, a])
    assert receipt.tx >= 1 and receipt.verified and len(receipt.keys) == 3
    assert ledger.get(m.bid) == m and ledger.get(a.bid) == a
    assert ledger.appraisals_of(m.bid) == [a]
    assert ledger.tx_of(f"bundle/{m.bid}") == receipt.tx
    with pytest.raises(DuplicateNonceError):
        ledger.commit_bundles([m, a])


def test_server_side_precondition_refuses_any_existing_key(ledger):
    """The KV write carries keyMustNotExist for every key, so even a writer
    that skips the client-side check cannot overwrite a record."""
    m, a = _pair()
    ledger.commit_bundles([m, a])
    tampered = m.model_copy(update={"error": "rewritten"})
    with pytest.raises(LedgerError) as e:
        ledger._write_batch([tampered])
    assert "precondition" in str(e.value).lower()
    assert ledger.get(m.bid) == m
    ledger.commit_blessing(BlessingRecord(bundle_bid=m.bid, protocol_id=m.protocol_id))
    with pytest.raises(LedgerError):
        ledger._write_batch([BlessingRecord(bundle_bid=m.bid, protocol_id=m.protocol_id, note="again")])


def test_history_is_in_tx_order_and_skips_sql_internals(ledger):
    pairs = [_pair() for _ in range(2)]
    txs = [ledger.commit_bundles(list(p)).tx for p in pairs]
    seen = [(tx, key) for tx, key, _rec in ledger.history()]
    assert [tx for tx, _ in seen if tx in txs] == sorted(tx for tx, _ in seen if tx in txs)
    for (m, a), tx in zip(pairs, txs):
        assert {key for t, key in seen if t == tx} == {f"bundle/{m.bid}", f"bundle/{a.bid}", f"judged_by/{m.bid}/{a.bid}"}
    assert all(key.split("/")[0] in ("bundle", "judged_by", "blessing") for _tx, key in seen)
    assert set(ledger.scan_prefix(f"judged_by/{pairs[0][0].bid}/")) == {f"judged_by/{pairs[0][0].bid}/{pairs[0][1].bid}"}


def test_head_blessing_follows_the_chain_not_ledger_order(ledger):
    m1, _ = _pair()
    m2, _ = _pair()
    ledger.commit_bundles([m1])
    ledger.commit_bundles([m2])
    heads = [h.bundle_bid for h in ledger.blessing_heads("proto")]  # the shared ledger may hold earlier blessings
    ledger.commit_blessing(BlessingRecord(bundle_bid=m2.bid, protocol_id="proto", supersedes=heads))
    ledger.commit_blessing(BlessingRecord(bundle_bid=m1.bid, protocol_id="proto", supersedes=[m2.bid]))
    assert ledger.head_blessing("proto").bundle_bid == m1.bid  # it superseded the other, whatever the order


def test_sql_mirror_rows_match_kv_content_hashes(ledger):
    m, a = _pair()
    ledger.commit_bundles([m, a])
    rows = ledger.mirror_query(
        "SELECT key, kind, role, passed, content_sha256 FROM attestation_records "
        "WHERE key = @mk OR input_bid = @bid", {"mk": f"bundle/{m.bid}", "bid": m.bid})
    by_key = {r[0] if isinstance(r, (list, tuple)) else r["key"]: r for r in rows}
    assert set(by_key) == {f"bundle/{m.bid}", f"bundle/{a.bid}", f"judged_by/{m.bid}/{a.bid}"}
    arow = by_key[f"bundle/{a.bid}"]
    vals = list(arow) if isinstance(arow, (list, tuple)) else list(arow.values())
    assert a.content_sha256() in vals and True in vals
    assert ledger.get_record(f"bundle/{a.bid}").content_sha256() == a.content_sha256()


def test_client_state_persists_and_advances(ledger, tmp_path):
    before = ledger.state()["tx_id"]
    m, a = _pair()
    ledger.commit_bundles([m, a])
    assert ledger.state()["tx_id"] > before
    assert list((tmp_path / "state").glob("immudb_state_*")), "PersistentRootService must persist the verified root"
    again = ImmudbLedger(ledger.config)
    assert again.get(a.bid).verdict == a.verdict


def test_bad_login_fails_closed(immudb_server, tmp_path):
    cfg = LedgerConfig(host=immudb_server["host"], port=immudb_server["port"], db=immudb_server["db"],
                       user=immudb_server["user"], password="Wrong-pass1!", state_dir=str(tmp_path / "s"))
    with pytest.raises(LedgerError, match="login failed"):
        ImmudbLedger(cfg)


def test_open_ledger_picks_the_file_backend_when_configured(tmp_path):
    led = open_ledger(LedgerConfig(ledger_dir=str(tmp_path / "l"), password="x"))
    assert led.state()["kind"] == "file"


def test_a_file_ledger_merges_into_immudb_and_back(ledger, tmp_path):
    """The scenario's merge step: a site's file ledger replayed into the
    shared immudb, then pulled back by another site."""
    from cvm_ledger.appraise import attest
    from cvm_ledger.ledger import FileLedger
    from cvm_ledger.prov import bless
    from cvm_ledger.runs import fetch_package, publish_measurement, run_measurement
    from cvm_ledger.sync import references, sync
    from helpers import FIXTURES, FakeSummarizer, SynthClient, bare_protocol_dir, synth_protocol_dir
    from cvm_ledger.cvm import ProtocolDir

    targets = [("hashfile", "a_targ", {"filepath": "/a"})]
    proto = ProtocolDir.load(synth_protocol_dir(tmp_path / "l1a", targets))
    cfg = LedgerConfig(ledger_dir=str(tmp_path / "site"), state_dir=str(tmp_path / "site-state"),
                       password="unused", appraiser_id="ap-site0000", verify_key_path="/nonexistent.pem")
    site = FileLedger(cfg.ledger_dir)
    ref = publish_measurement(run_measurement(SynthClient(targets), proto, FakeSummarizer()), site, cfg, FakeSummarizer())
    bless(site, cfg, ref.bid, supersedes=[h.bundle_bid for h in ledger.blessing_heads("l1a")])
    m, ap, _ = attest(SynthClient(targets), site, cfg, FakeSummarizer(), proto)

    rep = sync(site, ledger)
    assert rep.ok and rep.groups_written == 4 and rep.records_written == 5
    assert ledger.get(m.bid) == m and ledger.appraisals_of(m.bid) == [ap] and ledger.head_blessing("l1a").bundle_bid == ref.bid
    assert fetch_package(ledger, ref.bid)[1][0]["RawEv"]  # blobs are in immudb's store
    assert ledger.mirror_query("SELECT COUNT(*) FROM attestation_records WHERE protocol_id = 'l1a'")[0][0] >= 4  # pointers carry no protocol
    assert sync(site, ledger).records_skipped == 5

    other = FileLedger(tmp_path / "other")
    rep = sync(ledger, other, references(ledger, ["l1a"]))
    assert rep.ok and other.head_blessing("l1a").bundle_bid == ref.bid and fetch_package(other, ref.bid)[1][0]["RawEv"]


def test_immudb_to_immudb_merge_by_locator(immudb_server, tmp_path):
    """Two databases on the server: a site's immudb replayed into the central
    one through locators, then out to a file ledger that can appraise."""
    from cvm_ledger.appraise import attest
    from cvm_ledger.cvm import ProtocolDir
    from cvm_ledger.ledger import FileLedger
    from cvm_ledger.prov import bless
    from cvm_ledger.runs import fetch_package, publish_measurement, run_measurement
    from cvm_ledger.sync import open_locator, references, sync
    from helpers import FIXTURES, FakeSummarizer, SynthClient, bare_protocol_dir, synth_protocol_dir

    host, port, user, pw = immudb_server["host"], immudb_server["port"], immudb_server["user"], immudb_server["password"]
    for db in ("mergesrc", "mergedst"):  # the fixture's user is granted on both
        ImmudbLedger.bootstrap(LedgerConfig(host=host, port=port, db=db, user=user, password=pw))
    base = LedgerConfig(host=host, port=port, db="unused", user=user, password=pw, state_dir=str(tmp_path / "state"),
                        appraiser_id="ap-src00000", verify_key_path="/nonexistent.pem")
    src = open_locator(f"immudb://{user}@{host}:{port}/mergesrc", base)
    dst = open_locator(f"immudb://{user}@{host}:{port}/mergedst", base.model_copy(update={"state_dir": str(tmp_path / "state-dst")}))
    assert isinstance(src, ImmudbLedger) and src.db_name() == "mergesrc" and dst.db_name() == "mergedst"

    targets = [("hashfile", "a_targ", {"filepath": "/a"})]
    proto = ProtocolDir.load(synth_protocol_dir(tmp_path / "l1a", targets))
    ref = publish_measurement(run_measurement(SynthClient(targets), proto, FakeSummarizer()), src, base, FakeSummarizer())
    bless(src, base, ref.bid, note="site reference")
    m, ap, _ = attest(SynthClient(targets), src, base, FakeSummarizer(), proto)
    assert src.state()["tx_id"] >= 4

    rep = sync(src, dst)
    assert rep.ok and rep.groups_written == 4 and rep.records_written == 5 and rep.blobs_copied > 0
    assert dst.get(m.bid) == m and dst.get(ap.bid) == ap and dst.appraisals_of(m.bid) == [ap]
    assert dst.head_blessing("l1a").bundle_bid == ref.bid and dst.blessing_of(ref.bid).note == "site reference"
    assert fetch_package(dst, ap.bid)[1][0]["RawEv"]  # the appraisal package came with it
    assert dst.tx_of(f"bundle/{ref.bid}") < dst.tx_of(f"bundle/{ap.bid}")  # source order kept
    rep = sync(src, dst)
    assert rep.ok and rep.groups_written == 0 and rep.records_skipped == 5
    # the central database then serves a site that only needs the reference
    site = FileLedger(tmp_path / "site")
    rep = sync(dst, site, references(dst, ["l1a"]))
    assert rep.ok and rep.records_written == 2 and site.head_blessing("l1a").bundle_bid == ref.bid
    cfg_site = base.model_copy(update={"appraiser_id": "ap-site00000"})
    _m2, ap2, _ = attest(SynthClient(targets), site, cfg_site, FakeSummarizer(), proto)
    assert ap2.verdict.passed and ap2.golden_provenance[0].ref == f"blessing/{ref.bid}"
    assert sync(site, dst).records_written == 3 and len(dst.appraisals_of(_m2.bid)) == 1


def test_an_immudb_ledger_backs_up_to_a_git_clone(immudb_server, tmp_path):
    """Its own database: the shared one holds test records with blobs that never existed."""
    import subprocess

    from cvm_ledger.appraise import attest
    from cvm_ledger.cvm import ProtocolDir
    from cvm_ledger.ledger_git import GitLedger
    from cvm_ledger.prov import bless
    from cvm_ledger.runs import publish_measurement, run_measurement
    from cvm_ledger.sync import backup
    from helpers import FIXTURES, FakeSummarizer, SynthClient, bare_protocol_dir, synth_protocol_dir

    bare = tmp_path / "B.git"
    subprocess.run(["git", "init", "--bare", "--quiet", str(bare)], check=True)
    subprocess.run(["git", "clone", "--quiet", str(bare), str(tmp_path / "B")], check=True, capture_output=True)
    cfg = LedgerConfig(host=immudb_server["host"], port=immudb_server["port"], db="backupsrc", user=immudb_server["user"],
                       password=immudb_server["password"], state_dir=str(tmp_path / "state"), appraiser_id="ap-bk000000",
                       verify_key_path="/nonexistent.pem", backup=f"git:{tmp_path / 'B'}")
    ImmudbLedger.bootstrap(cfg)
    ledger = ImmudbLedger(cfg)
    targets = [("hashfile", "a_targ", {"filepath": "/a"})]
    proto = ProtocolDir.load(synth_protocol_dir(tmp_path / "l1a", targets))
    ref = publish_measurement(run_measurement(SynthClient(targets), proto, FakeSummarizer()), ledger, cfg, FakeSummarizer())
    bless(ledger, cfg, ref.bid, supersedes=[h.bundle_bid for h in ledger.blessing_heads("l1a")])
    attest(SynthClient(targets), ledger, cfg, FakeSummarizer(), proto)
    rep = backup(ledger, cfg)
    assert rep.ok and rep.commit and rep.records_written == len(list(ledger.history()))
    b = GitLedger(tmp_path / "B")
    assert b.head_blessing("l1a").bundle_bid == ref.bid and b.verify_chain() == len(b)
    assert backup(ledger, cfg).commit is None
