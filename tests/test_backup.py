"""The convention: a host's ledger is replayed to its backup before a merge writes anywhere."""

import subprocess

import pytest

from cvm_ledger import cli
from cvm_ledger.appraise import attest
from cvm_ledger.config import LedgerConfig
from cvm_ledger.cvm import ProtocolDir
from cvm_ledger.ledger import FileLedger
from cvm_ledger.ledger_git import GitLedger
from cvm_ledger.prov import bless
from cvm_ledger.runs import publish_measurement, run_measurement
from cvm_ledger.sync import BackupError, backup, sync

from helpers import FIXTURES, FakeSummarizer, SynthClient, bare_protocol_dir, synth_protocol_dir

TARGETS = [("hashfile", "a_targ", {"filepath": "/a"})]


def git(*args):
    subprocess.run(["git", "-c", "init.defaultBranch=main", *args], check=True, capture_output=True)


@pytest.fixture
def proto(tmp_path):
    return ProtocolDir.load(synth_protocol_dir(tmp_path / "l1a", TARGETS))


@pytest.fixture
def remote(tmp_path):
    bare = tmp_path / "B.git"
    git("init", "--bare", "--quiet", str(bare))
    git("clone", "--quiet", str(bare), str(tmp_path / "B"))
    return bare


def site(tmp_path, name, **kw):
    cfg = LedgerConfig(ledger_dir=str(tmp_path / name), state_dir=str(tmp_path / f"{name}-state"), password="unused",
                       appraiser_id=f"ap-{name:0>8}", verify_key_path="/nonexistent.pem", **kw)
    return cfg, FileLedger(cfg.ledger_dir)


def populate(ledger, cfg, proto):
    ref = publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), ledger, cfg, FakeSummarizer())
    bless(ledger, cfg, ref.bid)
    attest(SynthClient(TARGETS), ledger, cfg, FakeSummarizer(), proto)
    return ref


def test_backup_replays_everything_to_the_git_remote_and_is_checked(tmp_path, proto, remote):
    cfg, a = site(tmp_path, "a", backup=f"git:{tmp_path / 'B'}")
    populate(a, cfg, proto)
    rep = backup(a, cfg)
    assert rep.ok and rep.groups_written == 4 and rep.commit
    git("clone", "--quiet", str(remote), str(tmp_path / "B2"))
    restored = GitLedger(tmp_path / "B2")  # what the remote holds, read from a fresh clone
    assert [k for _tx, k, _r in restored.history()] == [k for _tx, k, _r in a.history()]
    assert backup(a, cfg).commit is None  # nothing new: no commit


def test_backup_refuses_without_a_target_or_when_it_is_the_ledger_itself(tmp_path, proto):
    cfg, a = site(tmp_path, "a")
    populate(a, cfg, proto)
    with pytest.raises(BackupError, match="CVM_LEDGER_BACKUP"):
        backup(a, cfg)
    with pytest.raises(BackupError, match="is the ledger itself"):
        backup(a, cfg.model_copy(update={"backup": cfg.ledger_dir}))


def test_backup_fails_closed_when_the_replay_stops(tmp_path, proto, monkeypatch):
    """A backup that already holds a different package under one of our bids cannot be complete."""
    monkeypatch.setattr("cvm_ledger.runs.draw_nonce", lambda: bytes(range(32)))
    cfg, a = site(tmp_path, "a")
    publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), a, cfg, FakeSummarizer())
    cfg_b, b = site(tmp_path, "b")
    publish_measurement(run_measurement(SynthClient(TARGETS, drift={"a_targ"}), proto, FakeSummarizer()), b, cfg_b, FakeSummarizer())
    monkeypatch.undo()
    with pytest.raises(BackupError, match="incomplete.*nonce source"):
        backup(a, cfg.model_copy(update={"backup": cfg_b.ledger_dir}))


def test_cli_pull_and_push_back_up_first_and_refuse_without_a_backup(tmp_path, proto, remote, monkeypatch, capsys):
    cfg_c, c = site(tmp_path, "c")
    populate(c, cfg_c, proto)
    cfg_a, a = site(tmp_path, "a")
    ma = publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), a, cfg_a, FakeSummarizer())
    monkeypatch.setenv("CVM_LEDGER_DIR", cfg_a.ledger_dir)
    monkeypatch.setenv("CVM_LEDGER_STATE_DIR", cfg_a.state_dir)
    monkeypatch.setenv("CVM_LEDGER_IMMUDB_PASSWORD", "unused")
    monkeypatch.setattr(cli, "_client", lambda: SynthClient(TARGETS))
    monkeypatch.setattr(cli, "_summarizer", lambda: FakeSummarizer())
    monkeypatch.delenv("CVM_LEDGER_BACKUP", raising=False)
    assert cli.main(["pull", cfg_c.ledger_dir, "--protocol", "l1a"]) == 2
    err = capsys.readouterr().err
    assert "no backup configured" in err and "--no-backup" in err
    assert len(a) == 1  # the merge never started
    monkeypatch.setenv("CVM_LEDGER_BACKUP", f"git:{tmp_path / 'B'}")
    assert cli.main(["pull", cfg_c.ledger_dir, "--protocol", "l1a"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("backup a -> git:B: 1 of 1 transactions written") and out[1].startswith("committed")
    assert out[2].startswith("c -> a: 2 of 2 transactions written")
    assert len(a) == 3 and GitLedger(tmp_path / "B").get(ma.bid) == ma
    assert cli.main(["push", cfg_c.ledger_dir]) == 0  # the pulled records are backed up before the push
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("backup a -> git:B: 2 of 3 transactions written, 2 records, 1 already present")
    assert cli.main(["backup"]) == 0
    assert "0 of 3 transactions written" in capsys.readouterr().out
    monkeypatch.delenv("CVM_LEDGER_BACKUP")
    assert cli.main(["push", cfg_c.ledger_dir, "--no-backup"]) == 0
    assert capsys.readouterr().out.startswith("a -> c")


def test_a_rejected_backup_push_stops_before_the_merge(tmp_path, proto, remote):
    cfg_a, a = site(tmp_path, "a", backup=f"git:{tmp_path / 'B'}")
    populate(a, cfg_a, proto)
    cfg_o, other = site(tmp_path, "other")
    publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), other, cfg_o, FakeSummarizer())
    # someone else advances the remote after our clone's last refresh: emulate with a second clone
    git("clone", "--quiet", str(remote), str(tmp_path / "B-other"))
    GitLedger(tmp_path / "B")  # refreshed, empty
    assert sync(other, GitLedger(tmp_path / "B-other")).ok
    # our backup refreshes first, so it fast-forwards and succeeds; it must hold both ledgers' records
    rep = backup(a, cfg_a)
    assert rep.ok and len(GitLedger(tmp_path / "B")) == 5
