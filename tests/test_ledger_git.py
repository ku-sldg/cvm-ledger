"""The git backend through a local bare remote: push from one clone, pull in another."""

import subprocess

import pytest

from cvm_ledger.appraise import attest
from cvm_ledger.common import LedgerError
from cvm_ledger.config import LedgerConfig
from cvm_ledger.cvm import ProtocolDir
from cvm_ledger.ledger import FileLedger
from cvm_ledger.ledger_git import GitLedger
from cvm_ledger.prov import bless
from cvm_ledger.runs import fetch_package, publish_measurement, run_measurement
from cvm_ledger.sync import open_locator, references, sync

from helpers import FIXTURES, FakeSummarizer, SynthClient, bare_protocol_dir, synth_protocol_dir

TARGETS = [("hashfile", "a_targ", {"filepath": "/a"})]


def git(*args):
    subprocess.run(["git", "-c", "init.defaultBranch=main", *args], check=True, capture_output=True)


@pytest.fixture
def remote(tmp_path):
    bare = tmp_path / "R.git"
    git("init", "--bare", "--quiet", str(bare))
    return bare


def clone(remote, path):
    git("clone", "--quiet", str(remote), str(path))
    return path


def site(tmp_path, name):
    cfg = LedgerConfig(ledger_dir=str(tmp_path / name), state_dir=str(tmp_path / f"{name}-state"),
                       password="unused", appraiser_id=f"ap-{name:0>8}", verify_key_path="/nonexistent.pem")
    return cfg, FileLedger(cfg.ledger_dir)


def test_push_to_a_clone_commits_and_pull_from_another_follows(tmp_path, remote):
    proto = ProtocolDir.load(synth_protocol_dir(tmp_path / "l1a", TARGETS))
    cfg_c, c = site(tmp_path, "c")
    ref = publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), c, cfg_c, FakeSummarizer())
    bless(c, cfg_c, ref.bid)
    # C pushes into its clone of R
    rc = GitLedger(clone(remote, tmp_path / "R-c"))
    assert rc.state()["kind"] == "git"
    rep = sync(c, rc)
    assert rep.ok and rep.groups_written == 2 and rep.commit and rc.state()["commit"] == rep.commit
    assert (tmp_path / "R-c" / ".gitignore").read_text().strip() == "ledger.lock"
    assert rc.log()[0].endswith("sync from c: 2 transactions, 2 records")
    assert not rc.git("status", "--porcelain")  # everything committed, lock file ignored
    # A pulls from its own clone, which fast-forwards from R
    ra = GitLedger(clone(remote, tmp_path / "R-a"))
    assert len(ra) == 2 and ra.head_blessing("l1a").bundle_bid == ref.bid
    cfg_a, a = site(tmp_path, "a")
    assert sync(ra, a, references(ra, ["l1a"])).records_written == 2
    m, ap, _ = attest(SynthClient(TARGETS), a, cfg_a, FakeSummarizer(), proto)
    assert ap.verdict.passed
    # A pushes its results through its clone; C's clone sees them on refresh
    rep = sync(a, ra)
    assert rep.ok and rep.records_written == 3 and rep.commit
    rc.refresh()
    assert len(rc) == 4 and rc.appraisals_of(m.bid)[0].bid == ap.bid and fetch_package(rc, m.bid)[1][0]["RawEv"]
    assert rc.verify_chain() == 4
    # a fresh machine restores everything from R by locator
    r3 = open_locator(f"git:{clone(remote, tmp_path / 'R-d')}", cfg_a)
    assert isinstance(r3, GitLedger)
    _cfg, d = site(tmp_path, "d")
    rep = sync(r3, d)
    assert rep.ok and len(d) == 4 and d.get(ap.bid) == ap
    # nothing to commit when nothing moved
    assert sync(d, r3).commit is None


def test_a_rejected_push_says_to_rerun(tmp_path, remote):
    proto = ProtocolDir.load(synth_protocol_dir(tmp_path / "l1a", TARGETS))
    cfg_a, a = site(tmp_path, "a")
    cfg_b, b = site(tmp_path, "b")
    publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), a, cfg_a, FakeSummarizer())
    publish_measurement(run_measurement(SynthClient(TARGETS), proto, FakeSummarizer()), b, cfg_b, FakeSummarizer())
    from cvm_ledger.sync import _replay, everything
    ra, rb = GitLedger(clone(remote, tmp_path / "R-a")), GitLedger(clone(remote, tmp_path / "R-b"))
    rb.refresh()
    assert sync(a, ra).ok  # R moves after rb refreshed and before it pushes
    assert _replay(b, rb, everything, True)[0].ok
    with pytest.raises(LedgerError, match="rerun the sync"):
        rb.commit_and_push("late")
    with pytest.raises(LedgerError, match="pull"):  # the local commit cannot fast-forward over R's
        rb.refresh()
    # a sync that refreshes first does not hit the race
    rb2 = GitLedger(clone(remote, tmp_path / "R-b2"))
    assert sync(b, rb2).ok and len(rb2) == 2


def test_not_a_clone(tmp_path):
    with pytest.raises(LedgerError, match="not a git clone"):
        GitLedger(tmp_path)
