"""Appraisal under an ontology: goldens from several chains, component classes, and the verdict read apart."""

import json

import pytest

from cvm_ledger import cli
from cvm_ledger.appraise import (ANCHORING, INTEGRITY, MISSING_GOLDEN_B64, PROTOCOL, RECORDED, RESULT, STACK, accepted, appraise, attest,
                                 classify, in_sync, inject_goldens, missing_golden, resolve_goldens)
from cvm_ledger.common import LedgerError
from cvm_ledger.config import LedgerConfig
from cvm_ledger.cvm import ProtocolDir
from cvm_ledger.ledger import FileLedger
from cvm_ledger.ontology import Ontology, OntologyError
from cvm_ledger.prov import bless, promote
from cvm_ledger.runs import fetch_package, publish_measurement, run_measurement
from cvm_ledger.sync import Ingest, sync

from helpers import FakeSummarizer, SynthClient, synth_protocol_dir

ONTOLOGY = """
schema: artifact-ontology/v0
project: t
roots: {project: .}
parties: {administrator: {}}
kinds:
  Spec: {content: digest, established: blessed, by: administrator}
  Tool: {content: digest, established: blessed, by: administrator}
  Gen:  {content: digest, established: generated, by: tool.gen}
artifacts:
  Spec/a: {at: "project:a"}
  Spec/b: {at: "project:b"}
  Tool/tool: {at: "project:tool"}
  Gen/x: {at: "project:x"}
  Gen/x.part: {of: Gen/x, region: part}
tools:
  tool:
    commands:
      gen:   {run: [tool, gen], reads: [Spec], writes: [Gen]}
      check: {run: [tool, check], reads: [Spec]}
"""

INPUTS = ["Spec/a", "Spec/b", "Tool/tool"]
CONFIG_KEYS = ["asp:hashfile", "input:manifest", "input:session", "input:term", "self", "version"]  # what the own chain supplies


def proto(tmp_path, chain, targets, recorded=()) -> ProtocolDir:
    """A protocol dir on `chain` measuring `targets`, under the ontology
    beside it; `recorded` targets go under a recording id: an alias of
    hashfile whose companion passes whatever it is given."""
    d = tmp_path / chain.replace("/", "_")
    if not d.exists():
        (tmp_path / "artifacts.yaml").write_text(ONTOLOGY)
        synth_protocol_dir(d, [("record_hashfile" if t in recorded else "hashfile", t, {"filepath": "/" + t}) for t in targets])
        (d / "meta.json").write_text(json.dumps({"id": chain, "ontology": "../artifacts.yaml"}))
        if recorded:
            session, manifest = json.loads((d / "session.json").read_text()), json.loads((d / "manifest.json").read_text())
            ctx = session["Session_Context"]
            ctx["ASP_Types"]["record_hashfile"] = ctx["ASP_Types"]["hashfile"]
            ctx["ASP_Comps"]["record_hashfile"] = "magic_appr"
            manifest["ASPS"] = sorted({*manifest["ASPS"], "record_hashfile"})
            manifest["ASP_FS_MAP"] = {**manifest.get("ASP_FS_MAP", {}), "record_hashfile": "hashfile"}
            (d / "session.json").write_text(json.dumps(session))
            (d / "manifest.json").write_text(json.dumps(manifest))
    return ProtocolDir.load(d)


@pytest.fixture
def config(tmp_path) -> LedgerConfig:
    return LedgerConfig(ledger_dir=str(tmp_path / "ledger"), state_dir=str(tmp_path / "state"),
                        password="unused", appraiser_id="ap-test", verify_key_path="/nonexistent.pem")


@pytest.fixture
def ledger(config) -> FileLedger:
    return FileLedger(config.ledger_dir)


def measure(ledger, config, p, drift=()):
    return publish_measurement(run_measurement(SynthClient(drift=drift), p, FakeSummarizer()), ledger, config, FakeSummarizer())


def provision(ledger, config, p, drift=()):
    rec = measure(ledger, config, p, drift)
    bless(ledger, config, rec.bid)
    return rec


def sanction(tmp_path, ledger, config, targets=INPUTS, drift=()):
    """One bless/ chain per input, each with a head."""
    return {t: provision(ledger, config, proto(tmp_path, f"bless/{t}", [t]), drift) for t in targets}


def judge(tmp_path):
    return proto(tmp_path, "judge/Check", [*INPUTS, "tool.check.result"])


def by_class(ledger, judged_bid, components):
    return {c.targ_id: k for c, k in zip(components, classify(ledger, judged_bid, components))}


# ── the loader ───────────────────────────────────────────────────────────────


def test_the_ontology_names_each_targets_chain():
    o = Ontology(ONTOLOGY)
    assert o.chain_of("Spec/a") == "bless/Spec/a" and o.chain_of("Gen/x") == "promote/tool.gen"
    assert o.is_result("tool.check.result") and not o.is_result("tool.nope.result") and not o.knows("Gen/x.part")
    assert o.commands["tool.gen"].reads == ["Spec/a", "Spec/b"] and o.commands["tool.gen"].writes == ["Gen/x"]
    assert o.expand(["Spec/*", "Tool"]) == ["Spec/a", "Spec/b", "Tool/tool"]
    with pytest.raises(OntologyError, match="is a view"):
        o.chain_of("Gen/x.part")
    with pytest.raises(OntologyError, match="not an artifact"):
        o.chain_of("Spec/z")


@pytest.mark.parametrize("old, new, error", [
    ("writes: [Gen]", "writes: []", "disagree on Gen/x"),
    ('at: "project:a"', 'at: "/abs/a"', "not <root>:<relpath>"),
    ("by: tool.gen", "by: tool.nope", "not a declared command"),
    ("  Spec: {content: digest, established: blessed, by: administrator}", "  Spec: {content: digest, established: blessed, by: nobody}", "not a declared party"),
    ("reads: [Spec], writes", "reads: [Nope], writes", "names no declared artifact"),
])
def test_a_malformed_ontology_is_refused(old, new, error):
    assert old in ONTOLOGY
    with pytest.raises(OntologyError, match=error):
        Ontology(ONTOLOGY.replace(old, new))


def test_a_protocol_cannot_measure_what_the_ontology_lacks(tmp_path, config, ledger):
    with pytest.raises(OntologyError, match="not declared in the ontology: Spec/z"):
        measure(ledger, config, proto(tmp_path, "bless/Spec/z", ["Spec/z"]))


# ── goldens from several chains ──────────────────────────────────────────────


def test_a_judgment_reads_each_targets_golden_from_its_own_chain(tmp_path, config, ledger):
    heads = sanction(tmp_path, ledger, config)
    m, a, comps = attest(SynthClient(), ledger, config, FakeSummarizer(), judge(tmp_path))
    assert m.ontology is not None and a.ontology == m.ontology and m.protocol_id == "judge/Check"
    classes = by_class(ledger, m.bid, comps)
    assert {t: classes[t] for t in INPUTS} == dict.fromkeys(INPUTS, ANCHORING)
    assert classes["tool.check.result"] == RESULT and classes["input:term"] == PROTOCOL and classes["input:evidence"] == INTEGRITY
    assert {classes[k] for k in ("self", "version", "asp:hashfile")} == {STACK}
    # the claim holds over sanctioned bytes; nobody has blessed the protocol that looked
    v = a.verdict
    assert (v.result, v.anchored, v.protocol, v.stack, v.passed) == ("clean", True, "unblessed", "unblessed", False)
    kinds = classify(ledger, m.bid, comps)
    assert accepted(comps, kinds) and not accepted(comps, kinds, strict=True)
    assert {f.cls for f in v.failing} == {PROTOCOL, STACK} and "input:evidence" not in [f.targ_id for f in v.failing]
    prov = {(g.source, g.chain): g for g in a.golden_provenance}
    for t in INPUTS:
        assert prov[("blessing", f"bless/{t}")].ref == f"blessing/{heads[t].bid}" and prov[("blessing", f"bless/{t}")].targets == [t]
    assert prov[("missing", "judge/Check")].targets == CONFIG_KEYS and prov[("live", None)].targets == ["tool.check.result"]
    assert prov[("request", None)].ref == f"bundle/{m.bid}"


def test_blessing_a_measurement_of_the_protocol_makes_it_the_reference_for_the_configuration(tmp_path, config, ledger):
    sanction(tmp_path, ledger, config)
    p = judge(tmp_path)
    authored = provision(ledger, config, p)  # the protocol author's blessing
    m, a, comps = attest(SynthClient(), ledger, config, FakeSummarizer(), p)
    assert a.verdict.passed and (a.verdict.protocol, a.verdict.stack) == ("blessed", "blessed")
    own = a.golden_provenance[0]  # the configuration's reference comes first
    assert own.chain == "judge/Check" and own.ref == f"blessing/{authored.bid}" and own.targets == CONFIG_KEYS
    # the author's blessed measurement supplies no target golden: those still come from the sanction chains
    assert not set(own.targets) & set(INPUTS)
    # a changed document: the protocol reads changed, the stack and everything else are untouched
    manifest = json.loads((tmp_path / "judge_Check" / "manifest.json").read_text())
    (tmp_path / "judge_Check" / "manifest.json").write_text(json.dumps({**manifest, "POLICY": [["x", "y"]]}))
    m2, a2, comps2 = attest(SynthClient(), ledger, config, FakeSummarizer(), ProtocolDir.load(tmp_path / "judge_Check"))
    v = a2.verdict
    assert (v.anchored, v.protocol, v.stack, v.passed) == (True, "changed", "blessed", False)
    assert [(f.targ_id, f.cls) for f in v.failing] == [("input:manifest", PROTOCOL)]
    # a rebuilt binary: the stack reads changed, the protocol does not
    m3, a3, _ = attest(SynthClient(drift={"asp:hashfile"}), ledger, config, FakeSummarizer(), p)
    assert (a3.verdict.protocol, a3.verdict.stack) == ("blessed", "changed") and {f.cls for f in a3.verdict.failing} == {STACK}


def test_a_judgment_follows_a_head_that_moves(tmp_path, config, ledger):
    sanction(tmp_path, ledger, config)
    p = judge(tmp_path)
    provision(ledger, config, p)
    # the tree changes: the judgment runs, unanchored, naming the artifact
    m, a, comps = attest(SynthClient(drift={"Spec/a"}), ledger, config, FakeSummarizer(), p)
    assert not a.verdict.anchored and [(f.targ_id, f.cls) for f in a.verdict.failing] == [("Spec/a", ANCHORING)]
    assert not accepted(comps, classify(ledger, m.bid, comps))
    # the administrator re-blesses that one artifact; the judgment is anchored again with no act of its own
    new_head = provision(ledger, config, proto(tmp_path, "bless/Spec/a", ["Spec/a"]), drift={"Spec/a"})
    m2, a2, _ = attest(SynthClient(drift={"Spec/a"}), ledger, config, FakeSummarizer(), p)
    assert a2.verdict.passed and a2.verdict.anchored and a2.verdict.protocol == "blessed"
    assert f"blessing/{new_head.bid}" in [g.ref for g in a2.golden_provenance]


def test_a_chain_with_no_head_fails_its_targets_only(tmp_path, config, ledger):
    sanction(tmp_path, ledger, config, targets=["Spec/a", "Tool/tool"])
    m, a, comps = attest(SynthClient(), ledger, config, FakeSummarizer(), judge(tmp_path))
    assert not a.verdict.anchored and [f.targ_id for f in a.verdict.failing if f.cls == ANCHORING] == ["Spec/b"]
    assert ("missing", "bless/Spec/b", ["Spec/b"]) in [(g.source, g.chain, g.targets) for g in a.golden_provenance]


def test_a_failed_tool_run_is_a_failed_result(tmp_path, config, ledger):
    sanction(tmp_path, ledger, config)
    m, a, comps = attest(SynthClient(drift={"tool.check.result"}), ledger, config, FakeSummarizer(), judge(tmp_path))
    assert a.verdict.anchored and a.verdict.result == "failed" and ("tool.check.result", RESULT) in [(f.targ_id, f.cls) for f in a.verdict.failing]
    assert not accepted(comps, classify(ledger, m.bid, comps))


def test_a_missing_golden_is_one_its_companion_can_read():
    comps = {"hashfile": "goldenbytes_appr", "hashfile_many": "hashfile_many_appr"}
    assert missing_golden("hashfile", comps) == MISSING_GOLDEN_B64 == missing_golden("hashfile_many", None)
    assert missing_golden("hashfile_many", comps) == "e30="  # {}: decodable, and no measured file set is empty
    evt = lambda a, t: {"EvidenceT_CONSTRUCTOR": "asp_evt", "EvidenceT_BODY": ["P0", {"ASP_ID": a, "ASP_ARGS": {"asp_targid": t}}, {"EvidenceT_CONSTRUCTOR": "mt_evt"}]}  # noqa: E731
    et = inject_goldens({"EvidenceT_CONSTRUCTOR": "split_evt", "EvidenceT_BODY": [evt("hashfile", "a"), evt("hashfile_many", "b")]}, {}, comps)
    assert [n["EvidenceT_BODY"][1]["ASP_ARGS"]["golden_b64"] for n in et["EvidenceT_BODY"]] == [MISSING_GOLDEN_B64, "e30="]


# ── the promote ──────────────────────────────────────────────────────────────


PROMOTE = [*INPUTS, "tool.gen.result", "Gen/x"]


def test_a_promote_is_judged_on_its_inputs_and_its_outputs_are_recorded(tmp_path, config, ledger):
    sanction(tmp_path, ledger, config)
    promote = proto(tmp_path, "promote/tool.gen", PROMOTE, recorded=["Gen/x"])
    summ = FakeSummarizer()
    m = measure(ledger, config, promote)
    a, comps = appraise(SynthClient(), ledger, config, summ, m.bid)  # before it is blessed
    classes = by_class(ledger, m.bid, comps)
    assert classes["Gen/x"] == RECORDED and classes["Spec/a"] == ANCHORING
    # the output is under the signature and judged against nothing: no earlier promote is needed
    assert "Gen/x" not in [f.targ_id for f in a.verdict.failing] and (a.verdict.anchored, a.verdict.result) == (True, "clean")
    assert ("recorded", "promote/tool.gen", ["Gen/x"]) in [(g.source, g.chain, g.targets) for g in a.golden_provenance]
    assert accepted(comps, classify(ledger, m.bid, comps)) and a.verdict.protocol == "unblessed"
    bless(ledger, config, m.bid)
    # generated code is anchored to the promote head, whichever id measured it there
    anchored = proto(tmp_path, "judge/GenAnchored", ["Gen/x"])
    m2, a2, _ = attest(SynthClient(), ledger, config, summ, anchored)
    assert a2.verdict.anchored and ("blessing", "promote/tool.gen", f"blessing/{m.bid}") in [(g.source, g.chain, g.ref) for g in a2.golden_provenance]
    m3, a3, comps3 = attest(SynthClient(drift={"Gen/x"}), ledger, config, summ, anchored)
    assert not a3.verdict.anchored and [(f.targ_id, f.cls) for f in a3.verdict.failing if f.cls == ANCHORING] == [("Gen/x", ANCHORING)]
    # a second promote whose output differs passes outright; one over unblessed inputs is not accepted
    m4 = measure(ledger, config, promote, drift={"Gen/x"})
    a4, comps4 = appraise(SynthClient(drift={"Gen/x"}), ledger, config, summ, m4.bid)
    assert a4.verdict.passed and a4.verdict.protocol == "blessed"
    m5 = measure(ledger, config, promote, drift={"Spec/b"})
    a5, comps5 = appraise(SynthClient(drift={"Spec/b"}), ledger, config, summ, m5.bid)
    assert not accepted(comps5, classify(ledger, m5.bid, comps5)) and not a5.verdict.anchored


def test_a_promote_advances_on_a_clean_exit_and_on_nothing_else(tmp_path, config, ledger):
    sanction(tmp_path, ledger, config, targets=["Spec/a", "Tool/tool"])  # Spec/b was never blessed
    p = proto(tmp_path, "promote/tool.gen", PROMOTE, recorded=["Gen/x"])
    summ = FakeSummarizer()
    # a run cannot be blessed by hand before anything shows it exited cleanly
    m0 = measure(ledger, config, p)
    with pytest.raises(LedgerError, match="becomes the reference only when its commands exited cleanly"):
        bless(ledger, config, m0.bid)
    # inputs that are not blessed, and one that drifted, do not hold it back: anchored is reported, not required
    m, a, comps, blessing = promote(SynthClient(drift={"Spec/a"}), ledger, config, summ, p)
    assert (a.verdict.result, a.verdict.anchored) == ("clean", False)
    assert blessing is not None and blessing.rests_on == [a.bid] and ledger.head_blessing("promote/tool.gen").bundle_bid == m.bid
    # a command that fails: the run is recorded, the reference stays
    m2, a2, comps2, blessing2 = promote(SynthClient(drift={"tool.gen.result"}), ledger, config, summ, p)
    assert a2.verdict.result == "failed" and blessing2 is None and ledger.head_blessing("promote/tool.gen").bundle_bid == m.bid
    with pytest.raises(LedgerError, match="becomes the reference only when"):
        bless(ledger, config, m2.bid)
    # sanctioned is a comparison made afterwards: the run read a drifted Spec/a and a Spec/b nobody blessed
    sync = {t: (head is not None, eq) for t, _c, head, eq in in_sync(ledger, "promote/tool.gen")}
    assert sync == {"Spec/a": (True, False), "Spec/b": (False, False), "Tool/tool": (True, True)}
    # blessing may follow: once the bytes the run read are blessed, it is in sync with no second run
    provision(ledger, config, proto(tmp_path, "bless/Spec/a", ["Spec/a"]), drift={"Spec/a"})
    provision(ledger, config, proto(tmp_path, "bless/Spec/b", ["Spec/b"]))
    assert all(eq for _t, _c, _h, eq in in_sync(ledger, "promote/tool.gen")) and ledger.head_blessing("promote/tool.gen").bundle_bid == m.bid
    with pytest.raises(LedgerError, match="has no reference run"):
        in_sync(ledger, "promote/tool.none")
    # only a promote can be promoted
    with pytest.raises(LedgerError, match="is not a promote"):
        promote(SynthClient(), ledger, config, summ, judge(tmp_path))


def test_cli_promote_reports_and_exits_by_the_advance(tmp_path, config, ledger, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_summarizer", lambda: FakeSummarizer())
    monkeypatch.setenv("CVM_LEDGER_DIR", config.ledger_dir)
    monkeypatch.setenv("CVM_LEDGER_STATE_DIR", config.state_dir)
    monkeypatch.setenv("CVM_LEDGER_VERIFY_KEY", "/nonexistent.pem")
    p = proto(tmp_path, "promote/tool.gen", PROMOTE, recorded=["Gen/x"])
    monkeypatch.setattr(cli, "_client", lambda: SynthClient())
    assert cli.main(["promote", p.path]) == 0  # nothing is blessed yet: it advances all the same
    out = capsys.readouterr().out
    assert "verdict: accepted (" in out and "result clean; not anchored" in out and "(not counted) [anchoring] Spec/a, Spec/b, Tool/tool" in out
    assert "reference of promote/tool.gen advanced: blessing/" in out
    monkeypatch.setattr(cli, "_client", lambda: SynthClient(drift={"tool.gen.result"}))
    assert cli.main(["promote", p.path]) == 1
    out = capsys.readouterr().out
    assert "verdict: FAIL" in out and "[result] tool.gen.result" in out and "not advanced" in out
    assert cli.main(["in-sync", "promote/tool.gen"]) == 1  # the reference stands; nothing it read is blessed
    out = capsys.readouterr().out
    assert "NOT in sync (0 of 3 inputs" in out and "Spec/a: bless/Spec/a has no head" in out
    assert cli.main(["provision", p.path]) == 2  # measure-then-bless is not how a promote advances
    assert "becomes the reference only when" in capsys.readouterr().err


def test_recording_is_for_a_promotes_own_outputs_and_nothing_else(tmp_path, config, ledger):
    with pytest.raises(OntologyError, match="Gen/x is written by promote/tool.gen: measure it under a recording id"):
        measure(ledger, config, proto(tmp_path, "promote/tool.gen", PROMOTE))
    (tmp_path / "p2").mkdir(), (tmp_path / "p3").mkdir()
    with pytest.raises(OntologyError, match="Spec/a is measured under magic_appr, which judges nothing"):
        measure(ledger, config, proto(tmp_path / "p2", "promote/tool.gen", PROMOTE, recorded=["Gen/x", "Spec/a"]))
    with pytest.raises(OntologyError, match="Gen/x is measured under magic_appr"):
        measure(ledger, config, proto(tmp_path / "p3", "judge/GenAnchored", ["Gen/x"], recorded=["Gen/x"]))


# ── overrides and refusals ───────────────────────────────────────────────────


def test_against_names_a_reference_per_chain(tmp_path, config, ledger):
    heads = sanction(tmp_path, ledger, config)
    newer = provision(ledger, config, proto(tmp_path, "bless/Spec/a", ["Spec/a"]), drift={"Spec/a"})
    p = judge(tmp_path)
    m = measure(ledger, config, p)  # the tree as first blessed
    summ = FakeSummarizer()
    a, _ = appraise(SynthClient(), ledger, config, summ, m.bid)
    assert not a.verdict.anchored  # the head of bless/Spec/a has moved on
    a2, _ = appraise(SynthClient(), ledger, config, summ, m.bid, against=[f"bless/Spec/a={heads['Spec/a'].bid}"])
    assert a2.verdict.anchored and f"bundle/{heads['Spec/a'].bid}" in [g.ref for g in a2.golden_provenance]
    with pytest.raises(LedgerError, match="is of protocol bless/Spec/a, not bless/Spec/b"):
        appraise(SynthClient(), ledger, config, summ, m.bid, against={"bless/Spec/b": newer.bid})
    with pytest.raises(LedgerError, match="--against names bless/Nope/x, which no target"):
        appraise(SynthClient(), ledger, config, summ, m.bid, against=[f"bless/Nope/x={newer.bid}"])
    with pytest.raises(LedgerError, match="one reference per chain"):
        appraise(SynthClient(), ledger, config, summ, m.bid, against=["a=1", "a=2"])
    # a bare reference is the protocol's own chain
    own = measure(ledger, config, p)
    a3, _ = appraise(SynthClient(), ledger, config, summ, m.bid, against=own.bid)
    assert a3.golden_provenance[0].ref == f"bundle/{own.bid}" and a3.verdict.protocol == "blessed"
    with pytest.raises(LedgerError, match="its own reference"):
        appraise(SynthClient(), ledger, config, summ, heads["Spec/b"].bid)


def test_without_an_ontology_a_chain_override_is_refused(tmp_path, config, ledger):
    plain = ProtocolDir.load(synth_protocol_dir(tmp_path / "plain", [("hashfile", "t", {"filepath": "/t"})]))
    ref = provision(ledger, config, plain)
    m = measure(ledger, config, plain)
    assert m.ontology is None
    with pytest.raises(LedgerError, match="taken under an ontology"):
        appraise(SynthClient(), ledger, config, FakeSummarizer(), m.bid, against=[f"plain={ref.bid}"])
    a, comps = appraise(SynthClient(), ledger, config, FakeSummarizer(), m.bid)
    assert a.verdict.passed and (a.verdict.result, a.verdict.anchored, a.verdict.protocol, a.verdict.stack) == (None, None, None, None)
    assert classify(ledger, m.bid, comps) is None


def test_resolution_reads_the_archived_ontology_not_the_one_on_disk(tmp_path, config, ledger):
    sanction(tmp_path, ledger, config)
    m = measure(ledger, config, judge(tmp_path))
    (tmp_path / "artifacts.yaml").write_text("artifacts: {}\n")  # the project moves on
    _rec, payload, _session = fetch_package(ledger, m.bid)
    goldens, prov = resolve_goldens(ledger, m, payload, FakeSummarizer())
    assert set(INPUTS) <= set(goldens) and len([g for g in prov if g.source == "blessing"]) == 3


# ── the CLI and merging ──────────────────────────────────────────────────────


def test_cli_reports_the_reading_and_exits_by_it(tmp_path, config, ledger, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_client", lambda: SynthClient())
    monkeypatch.setattr(cli, "_summarizer", lambda: FakeSummarizer())
    monkeypatch.setenv("CVM_LEDGER_DIR", config.ledger_dir)
    monkeypatch.setenv("CVM_LEDGER_STATE_DIR", config.state_dir)
    monkeypatch.setenv("CVM_LEDGER_VERIFY_KEY", "/nonexistent.pem")
    sanction(tmp_path, ledger, config)
    p = judge(tmp_path)
    assert cli.main(["attest", p.path]) == 0
    out = capsys.readouterr().out
    assert "verdict: accepted (" in out and "result clean; anchored; protocol unblessed; stack unblessed" in out
    assert "(not counted) [protocol] input:manifest, input:session, input:term" in out and "(not counted) [stack] " in out
    assert cli.main(["attest", p.path, "--strict"]) == 1
    out = capsys.readouterr().out
    assert "verdict: FAIL" in out and "[protocol] input:term: goldenbytes_appr" in out
    assert cli.main(["provision", p.path]) == 0  # the protocol author
    capsys.readouterr()
    assert cli.main(["attest", p.path, "--strict"]) == 0
    out = capsys.readouterr().out
    assert "verdict: passed (" in out and "result clean; anchored; protocol blessed; stack blessed" in out


def test_ontology_bundles_merge_with_their_ontology_and_are_reread(tmp_path, config, ledger):
    sanction(tmp_path, ledger, config)
    p = judge(tmp_path)
    provision(ledger, config, p)
    summ = FakeSummarizer()
    m, a, _ = attest(SynthClient(), ledger, config, summ, p)
    m2, a2, _ = attest(SynthClient(drift={"Spec/a"}), ledger, config, summ, p)
    cfg_c = LedgerConfig(ledger_dir=str(tmp_path / "c"), state_dir=str(tmp_path / "c-state"), password="unused",
                         appraiser_id="ap-cccccccc", verify_key_path="/nonexistent.pem")
    c = FileLedger(cfg_c.ledger_dir)
    rep = sync(ledger, c, ingest=Ingest(SynthClient(), summ, cfg_c))
    assert rep.ok, rep.lines()
    assert c.get(a.bid) == a and c.blobs.ontology_text(c.get(m.bid)) == ONTOLOGY
    # a record that claims more than its package gives is refused
    lied = a2.model_copy(update={"verdict": a2.verdict.model_copy(update={"anchored": True})})
    relabelled = a.model_copy(update={"verdict": a.verdict.model_copy(update={"protocol": "unblessed"})})
    d = FileLedger(tmp_path / "d")
    from cvm_ledger.sync import check_bundle
    for ref in [g.ref for g in a2.golden_provenance if g.ref]:
        assert ledger.exists(ref)
    for forged in (lied, relabelled):
        with pytest.raises(LedgerError, match="the verdict's reading or a component's class"):
            check_bundle(forged, ledger, lambda bid: ledger.get(bid), summ)
    check_bundle(a2, ledger, lambda bid: ledger.get(bid), summ)
    assert len(d) == 0
