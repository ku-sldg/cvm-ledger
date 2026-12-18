"""The real CVM end to end: measure, publish, bless, show, provision, through
the CLI with a FileLedger. Needs the built `cvm` and the ASP binaries."""

import base64
import hashlib
import json
import os
import shutil

import pytest

from cvm_ledger.cli import main
from cvm_ledger.config import CvmConfig
from cvm_ledger.ledger import FileLedger, slot_layout

from helpers import FIXTURES, bare_protocol_dir

pytestmark = pytest.mark.cvm


@pytest.fixture
def env(tmp_path, monkeypatch):
    cfg = CvmConfig()
    if not os.path.isfile(cfg.cvm_binary) or not os.path.isfile(os.path.join(cfg.asp_bin, "check_nonce")):
        pytest.skip("CVM binary or ASP binaries not built")
    monkeypatch.setenv("CVM_LEDGER_DIR", str(tmp_path / "ledger"))
    monkeypatch.setenv("CVM_LEDGER_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("CVM_LEDGER_IMMUDB_PASSWORD", "unused")
    proto = bare_protocol_dir(FIXTURES / "temp_control_aadl_slang_l1a", tmp_path / "l1a")
    # one target re-pointed at a scratch copy, so the smoke can edit it
    args = json.loads((proto / "asp_args.json").read_text())
    first = next(iter(args["hashfile"].values()))
    editable = tmp_path / "editable.aadl"
    shutil.copy(first["filepath"], editable)
    first["filepath"] = str(editable)
    (proto / "asp_args.json").write_text(json.dumps(args, indent=1))
    return {"proto": str(proto), "ledger": tmp_path / "ledger", "tmp": tmp_path,
            "editable": editable, "edited_targ": first["asp_targid"]}


def test_measure_publish_bless_show_provision(env, capsys):
    out = env["tmp"] / "bd"
    assert main(["measure", env["proto"], "--no-publish", "-o", str(out)]) == 0
    assert capsys.readouterr().out.strip() == str(out)
    assert sorted(p.name for p in out.iterdir()) == ["bundle.json", "manifest.json", "request.json", "response.json"]
    resp = json.loads((out / "response.json").read_text())
    assert resp["SUCCESS"] and resp["PAYLOAD"][0]["RawEv"]
    assert not env["ledger"].exists()

    assert main(["publish", str(out)]) == 0
    bid = capsys.readouterr().out.strip()
    assert len(bid) == 64
    led = FileLedger(env["ledger"])
    rec = led.get(bid)
    assert rec.signature.asp == "sig" and rec.protocol_id == "l1a" and rec.rawev_count == len(resp["PAYLOAD"][0]["RawEv"])

    assert main(["publish", str(out)]) == 2  # the same package again
    assert "already published" in capsys.readouterr().err

    assert main(["bless", bid, "--note", "smoke"]) == 0
    assert capsys.readouterr().out.strip() == f"blessing/{bid}"
    assert main(["show", bid]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["blessed"]["note"] == "smoke" and shown["prov"]["cvm_version"]
    # the executor, every dispatched ASP and the four inputs, as the CVM measured them
    assert set(shown["prov"]["values"]) == {"self", "version", "asp:hashfile", "input:manifest", "input:session", "input:term", "input:evidence"}

    assert main(["provision", env["proto"]]) == 0
    bid2 = capsys.readouterr().out.strip()
    assert bid2 != bid
    led = FileLedger(env["ledger"])
    assert led.head_blessing("l1a").bundle_bid == bid2 and led.blessing_of(bid2).supersedes == [bid] and len(led.blessings("l1a")) == 2
    assert main(["provision", env["proto"], "--no-publish"]) == 2
    assert "refused" in capsys.readouterr().err

    assert main(["measure", env["proto"]]) == 0
    bid3 = capsys.readouterr().out.strip()
    assert FileLedger(env["ledger"]).get(bid3).role == "measurement"
    assert main(["show", "0" * 64]) == 2


def test_attest_and_appraise_against_the_blessing(env, capsys):
    assert main(["provision", env["proto"], "--note", "ref"]) == 0
    ref = capsys.readouterr().out.strip()

    assert main(["attest", env["proto"]]) == 0
    mbid, abid, verdict = capsys.readouterr().out.splitlines()
    assert verdict == "verdict: pass (17 components)"
    led = FileLedger(env["ledger"])
    arec = led.get(abid)
    judged_raw = b"".join(base64.b64decode(x) for x in led.blobs.package(led.get(mbid))[0]["RawEv"])
    assert arec.role == "appraisal" and arec.inputs[0].bid == mbid
    assert arec.inputs[0].binding_hash == hashlib.sha256(bytes.fromhex(abid) + judged_raw).hexdigest()
    comps = json.loads(led.blobs.get(arec.verdict.components_blob))
    assert {c["targ_id"] for c in comps} >= {"nonce_1", "nonce_2"}
    inputs = {c["targ_id"]: c["passed"] for c in comps if (c["targ_id"] or "").startswith("input:")}
    assert inputs == {"input:manifest": True, "input:session": True, "input:term": True, "input:evidence": True}  # the tool's digests are the CVM's
    assert arec.golden_provenance[1].source == "request" and arec.golden_provenance[1].ref == f"bundle/{mbid}"
    assert arec.golden_provenance[0].ref == f"blessing/{ref}" and env["edited_targ"] in arec.golden_provenance[0].targets
    assert arec.verdict.interpreter == "verified-summary" and arec.signature.asp == "sig"
    apkg = led.blobs.package(arec)
    slots = [sp.asp for sp in slot_layout(apkg[1], led.blobs.request_input(arec, "session"))]
    assert slots[:9] == ["sig", "prov:self", "prov:version"] + ["prov:input"] * 4 + ["prov:asp", "hashevidence"]  # the appraiser's inputs are signed
    assert slots[9:11] == ["check_nonce", "<nonce_evt>"] and len(apkg[0]["RawEv"]) == len(slots)

    with open(env["editable"], "a") as f:
        f.write("\n-- edited after the blessing\n")
    assert main(["attest", env["proto"]]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[2] == "verdict: FAIL (1 of 17 components)" and out[3].startswith(f"  {env['edited_targ']}: goldenbytes_appr:")
    mbid2 = out[0]
    assert main(["show", mbid2]) == 0
    judged = json.loads(capsys.readouterr().out)
    assert judged["judged_by"][0]["passed"] is False and judged["judged_by"][0]["against"] == [f"blessing/{ref}"]

    # the same bundle judged against the edited measurement as reference: everything matches
    assert main(["appraise", mbid2, "--against", mbid2]) == 2
    assert "its own reference" in capsys.readouterr().err
    out = env["tmp"] / "appraisal"
    assert main(["appraise", mbid2, "--against", ref, "--no-publish", "-o", str(out)]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == str(out) and lines[1].startswith("verdict: FAIL")
    assert json.loads((out / "bundle.json").read_text())["judged"] == mbid2
    assert main(["publish", str(out)]) == 1
    abid2 = capsys.readouterr().out.splitlines()[0]
    assert main(["publish", str(out)]) == 2
    assert "already published" in capsys.readouterr().err
    assert main(["show", abid2]) == 0
    rec = json.loads(capsys.readouterr().out)["record"]
    assert rec["verdict"]["passed"] is False and rec["verdict"]["failing"][0]["targ_id"] == env["edited_targ"]
    assert rec["golden_provenance"][0]["ref"] == f"bundle/{ref}"


def test_scenario_three_sites_and_a_git_remote(env, tmp_path, monkeypatch, capsys):
    """Section 12's scenario on the real CVM: C provisions and pushes to R;
    A pulls, attests, pushes back; C mirrors; a fresh D restores from R."""
    import subprocess

    from cvm_ledger.ledger_git import GitLedger

    def site(name):
        monkeypatch.setenv("CVM_LEDGER_DIR", str(tmp_path / name))
        monkeypatch.setenv("CVM_LEDGER_STATE_DIR", str(tmp_path / f"{name}-state"))

    def run(*argv):
        if argv[0] in ("push", "pull"):
            argv = (*argv, "--no-backup")  # the backup convention has its own tests
        code = main(list(argv))
        out = capsys.readouterr()
        return code, out.out.strip().splitlines(), out.err

    bare = tmp_path / "R.git"
    subprocess.run(["git", "init", "--bare", "--quiet", str(bare)], check=True)
    for who in ("c", "a", "d"):
        subprocess.run(["git", "clone", "--quiet", str(bare), str(tmp_path / f"R-{who}")], check=True, capture_output=True)

    site("c")
    code, out, _ = run("provision", env["proto"], "--note", "golden")
    assert code == 0
    ref = out[0]
    code, out, _ = run("push", f"git:{tmp_path / 'R-c'}")
    assert code == 0 and "2 of 2 transactions written" in out[0] and out[1].startswith("committed")

    site("a")
    code, out, _ = run("pull", f"git:{tmp_path / 'R-a'}", "--protocol", "l1a")
    assert code == 0 and "2 of 2 transactions written, 2 records" in out[0]
    assert not any(line.startswith("appraised") for line in out)  # the reference itself is not appraised
    code, out, _ = run("attest", env["proto"])
    assert code == 0 and out[2] == "verdict: pass (17 components)"
    mbid, abid = out[0], out[1]
    assert FileLedger(tmp_path / "a").get(abid).golden_provenance[0].ref == f"blessing/{ref}"
    code, out, _ = run("push", f"git:{tmp_path / 'R-a'}")
    assert code == 0 and "2 of 4 transactions written, 3 records, 2 already present" in out[0]

    site("c")
    code, out, _ = run("pull", f"git:{tmp_path / 'R-c'}")  # everything: C mirrors what A pushed, and judges it itself
    assert code == 0 and "2 of 4 transactions written, 3 records" in out[0]
    assert out[1] == "appraised 1 merged measurements locally, 0 failed"
    c = FileLedger(tmp_path / "c")
    judgments = c.appraisals_of(mbid)
    assert judgments[0].bid == abid and len(judgments) == 2 and all(j.verdict.passed for j in judgments)
    assert len({j.appraiser_id for j in judgments}) == 2  # A's claim and C's own verdict

    site("d")
    code, out, _ = run("pull", f"git:{tmp_path / 'R-d'}")
    assert code == 0 and "4 of 4 transactions written, 5 records" in out[0]
    d = FileLedger(tmp_path / "d")
    assert d.verify_chain() == 5 and d.head_blessing("l1a").bundle_bid == ref  # four merged, one its own appraisal
    assert len(d.appraisals_of(mbid)) == 2 and all(j.verdict.passed for j in d.appraisals_of(mbid))
    code, out, _ = run("show", abid)
    assert code == 0 and json.loads("\n".join(out))["record"]["inputs"][0]["bid"] == mbid
    r = GitLedger(tmp_path / "R-d")
    assert len(r.log()) == 2 and all("sync from" in line for line in r.log())


def test_the_evidence_type_is_recomputed_by_the_verified_tool(env, capsys, tmp_path):
    """Publish checks every package's type with copland_evidence_tools; a
    site that relabels a target in a real package is refused on merge."""
    from cvm_ledger.bundle_dir import Bundle
    from cvm_ledger.config import CvmConfig, LedgerConfig
    from cvm_ledger.cvm import CvmSubprocessClient, ProtocolDir
    from cvm_ledger.ledger import describe_package
    from cvm_ledger.runs import issued_nonce, ledger_protocol, measurement_record, measurement_request
    from cvm_ledger.summarizer import VerifiedSummarizer, check_evidence_type
    from cvm_ledger.sync import Ingest, sync
    from helpers import relabel_target

    assert main(["provision", env["proto"], "--note", "ref"]) == 0
    capsys.readouterr()
    assert main(["attest", env["proto"]]) == 0
    mbid, abid, _verdict = capsys.readouterr().out.splitlines()
    led = FileLedger(env["ledger"])
    summ = VerifiedSummarizer(CvmConfig().evidence_tools)
    for bid in (mbid, abid):  # both kinds of package, the appraisal under its reshaped term
        rec = led.get(bid)
        check_evidence_type(led.blobs.package(rec), led.blobs.request_input(rec, "term"),
                            led.blobs.request_input(rec, "evidence"), led.blobs.request_input(rec, "session"), summ)

    lp = ledger_protocol(ProtocolDir.load(env["proto"]))
    request = measurement_request(lp)
    response = CvmSubprocessClient().run(lp.manifest, request)
    relabel_target(response["PAYLOAD"][1], env["edited_targ"], "z_targ")
    bundle = Bundle.of_run("l1a", lp.manifest, request, response)
    cfg_site = LedgerConfig(ledger_dir=str(tmp_path / "site"), state_dir=str(tmp_path / "site_state"), password="unused")
    site = FileLedger(cfg_site.ledger_dir)
    desc = describe_package(bundle.payload, bundle.session)
    desc.bid = issued_nonce(request).hex()
    site.commit_bundles([measurement_record(bundle, desc, site, cfg_site)])
    report = sync(site, led, ingest=Ingest(CvmSubprocessClient(), summ, LedgerConfig()))
    assert not report.ok and "evidence type is not what its term and input evidence yield" in report.stopped
    assert len(led.bundles()) == 3 and not led.exists(f"bundle/{site.bundles()[0].bid}")  # the reference, the attest pair; nothing merged


def test_the_cvm_runs_an_ill_typed_term_that_the_ledger_refuses(env, tmp_path):
    """Two hashfiles in sequence: eval types it and the CVM packages it, but
    typeof (tc_extend_in_none) does not, so the ledger refuses before running."""
    from cvm_ledger.cvm import CvmSubprocessClient, ProtocolDir
    from cvm_ledger.runs import ledger_protocol, measurement_request, run_measurement
    from cvm_ledger.summarizer import IllTypedTerm, VerifiedSummarizer
    from helpers import synth_protocol_dir
    from pathlib import Path

    args = json.loads((Path(env["proto"]) / "asp_args.json").read_text())["hashfile"]
    targets = [("hashfile", t, {"filepath": a["filepath"], "env_var": a["env_var"]}) for t, a in list(args.items())[:2]]
    proto = ProtocolDir.load(synth_protocol_dir(tmp_path / "seq", targets, seq="lseq"))
    lp = ledger_protocol(proto)
    response = CvmSubprocessClient().run(lp.manifest, measurement_request(lp))
    assert response["SUCCESS"]  # the CVM has no objection
    with pytest.raises(IllTypedTerm):
        run_measurement(CvmSubprocessClient(), proto, VerifiedSummarizer(CvmConfig().evidence_tools))
