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
