"""The specification, the instance file, the concretizer, conformance, and appraisal under them."""

import json
import os

import pytest

from cvm_ledger import cli
from cvm_ledger.appraise import ANCHORING, INTEGRITY, RECORDED, RESULT, STACK, accepted, appraise, attest, classify, in_sync
from cvm_ledger.appraise import resolve_goldens
from cvm_ledger.audit import RegionCut, audit, clause_text, cut_rule
from cvm_ledger.common import LedgerError
from cvm_ledger.config import CvmConfig, LedgerConfig
from cvm_ledger.conformance import check_bundle, check_directory
from cvm_ledger.cvm import ProtocolDir
from cvm_ledger.ledger import FileLedger
from cvm_ledger.plan import chains, concretize, directory_of, plan
from cvm_ledger.prov import bless, promote
from cvm_ledger.runs import fetch_package, publish_measurement, run_measurement
from cvm_ledger.spec import Instance, SpecError, Specification
from cvm_ledger.sync import Ingest, check_bundle as check_record, sync

from helpers import FakeCutter, FakeSummarizer, SynthClient

ARTIFACTS = """
roots: [project, assurance]
parties: {administrator: blesses, reviewer: signs off}
kinds:
  Spec:      {per: file, content: digest, established: blessed, by: administrator, at: "project:spec/{file}"}
  Model:     {per: file, content: bytes, established: blessed, by: administrator, at: "project:model/{file}"}
  Contract:  {per: component, view-of: Model, region: block}
  Tool:      {per: name, content: digest, established: blessed, by: administrator}
  Gen:       {per: name, content: digest, established: generated, by: tool.gen, at: "project:gen/{name}"}
  Instance:  {per: project, content: bytes, established: generated, by: tool.gen, at: "assurance:instance.yaml"}
  Impl:      {per: component, content: bytes, established: recorded, at: "project:impl/{crate}.rs"}
  Impl.part: {per: component, view-of: Impl, region: part, established: generated, by: tool.gen}
  Impl.todo: {per: component, view-of: Impl, region: unbuilt}
tools:
  tool:
    at: "project:bin/tool"
    commands:
      gen:   {run: [tool, gen, "{mode}", "project:spec:assurance:."], reads: [Spec, Model], writes: [Gen, Instance, Impl.part]}
      check: {run: [tool, check], reads: [Spec]}
      "verify/{c}": {one-per: Impl, run: [tool, verify, "{crate}"], reads: ["Impl/{c}"]}
"""
PROTOCOLS = """
measure:
  digest: {asp: hashfile, companion: goldenbytes_appr, recording: record_hashfile}
  bytes:  {asp: readfile, companion: goldenbytes_appr, recording: record_readfile}
always-pass: magic_appr
regions:
  part:    {read-as: read_part, binary: readfile, companion: part_region_appr, cut: markers}
  block:   {read-as: read_block, binary: readfile, companion: block_region_appr, cut: gumbo, args: {part_def: "{part_def}"}}
  unbuilt: {status: to build}
run:
  tool: {asp: run_tool, companion: run_tool_appr}
terms:
  bless:   [artifact]
  promote: [reads, tool, commands, writes]
  judge:   [targets, commands]
"""
JUDGMENTS = """
judgments:
  Check:
    evidence: {targets: [Spec, Tool/tool], commands: [tool.check], protocol: judge/Check}
  GenAnchored:
    evidence: {targets: [Gen, Instance], protocol: judge/GenAnchored}
  "Verified/{c}":
    one-per: Impl
    evidence: {targets: ["Impl/{c}", "Impl/{c}.part", Gen/x], commands: ["tool.verify/{c}"], protocol: judge/Verified}
  "Aligned/{c}":
    one-per: Contract
    evidence: {targets: ["Contract/{c}", "Impl/{c}.part", "Impl/{c}.todo", Tool/tool], protocol: judge/Aligned}
  Later:
    evidence: {targets: [Spec], protocol: null}
"""
STACK_FILE = """
roots: {cvm: $CVM, asp_bin: $ASP}
kinds:
  Primitive: {content: digest, established: blessed, by: administrator}
artifacts:
  Primitive/cvm:          {at: "cvm:.", measured-by: prov.self}
  Primitive/asp.hashfile: {at: "asp_bin:hashfile", measured-by: prov.asp}
  Primitive/asp.readfile: {at: "asp_bin:readfile", measured-by: prov.asp}
  Primitive/asp.run_tool: {at: "asp_bin:run_tool", measured-by: prov.asp}
"""
# what the synthetic CVM reads where a real one would hash a binary: a primitive's digest is the slot the CVM reports for it
STACK_VALUES = {"Primitive/cvm": b"self:v1", "Primitive/asp.hashfile": b"asp:hashfile:v1", "Primitive/asp.readfile": b"asp:readfile:v1",
                "Primitive/asp.run_tool": b"asp:run_tool:v1", "asp:record_hashfile": b"asp:hashfile:v1", "asp:record_readfile": b"asp:readfile:v1",
                "asp:read_part": b"asp:readfile:v1", "asp:read_block": b"asp:readfile:v1"}


def instance_text(gen=("x",), impl=("a1",), generated=True) -> str:
    inst = {"Spec": ["a", "b"], "Model": ["m"]}
    if generated:
        inst.update({"Gen": list(gen), "Instance": True, "Impl": list(impl), "Impl.part": list(impl),
                     "Contract": {c: {"of": "m", "part_def": "A_i"} for c in impl}})
    return json.dumps({"parameters": {"mode": "fast"}, "components": [{"c": "a1", "crate": "a1_a1"}, {"c": "b2", "crate": "b2_b2"}], "instances": inst})


class Project:
    """A specification, an instance file and the protocols concretized from them."""

    def __init__(self, tmp_path, stack=False, **kw):
        self.tmp, self.stack = tmp_path, stack
        files = {"artifacts.yaml": ARTIFACTS, "protocols.yaml": PROTOCOLS, "judgments.yaml": JUDGMENTS}
        if stack:
            files["attestation-stack.yaml"] = STACK_FILE
        self.spec = Specification(files, {"project": "/p", "assurance": "/a", "cvm": "/bin/cvm", "asp_bin": "/asps"})
        self.set_instance(**kw)

    def set_instance(self, **kw):
        self.text = instance_text(**kw)
        self.inst = Instance(self.text)

    def concretize(self, name="protocols"):
        self.out = self.tmp / name
        return concretize(self.spec, self.inst, self.out)

    def proto(self, chain) -> ProtocolDir:
        return ProtocolDir.load(self.out / directory_of(chain))

    def client(self, drift=(), text=None) -> SynthClient:
        """A synthetic CVM that reads this project's instance file where a run records it."""
        files = {"Instance": (text or self.text).encode(), **(STACK_VALUES if self.stack else {})}
        return SynthClient(drift=drift, files=files)


@pytest.fixture
def config(tmp_path) -> LedgerConfig:
    return LedgerConfig(ledger_dir=str(tmp_path / "ledger"), state_dir=str(tmp_path / "state"),
                        password="unused", appraiser_id="ap-test", verify_key_path="/nonexistent.pem")


@pytest.fixture
def ledger(config) -> FileLedger:
    return FileLedger(config.ledger_dir)


SUMM = FakeSummarizer()


def measure(ledger, config, pr, chain, drift=()):
    return publish_measurement(run_measurement(pr.client(drift), pr.proto(chain), SUMM), ledger, config, SUMM)


def provision(ledger, config, pr, chain, drift=()):
    rec = measure(ledger, config, pr, chain, drift)
    bless(ledger, config, rec.bid)
    return rec


def sanction(ledger, config, pr, drift=()):
    """Every bless/ chain of the project gets a head."""
    return {c: provision(ledger, config, pr, c, drift) for c in chains(pr.spec, pr.inst) if c.startswith("bless/")}


def by_class(ledger, bid, comps):
    return {c.targ_id: k for c, k in zip(comps, classify(ledger, bid, comps))}


# ── the specification ────────────────────────────────────────────────────────


def test_the_kind_decides_how_an_id_is_read_and_where_its_golden_is(tmp_path):
    s = Project(tmp_path, stack=True).spec
    assert s.chain_of("Spec/a.v2.txt") == "bless/Spec/a.v2.txt" and s.parse("Spec/a.v2.txt")[1] == "a.v2.txt"  # a file kind takes the path whole
    assert s.chain_of("Gen/x") == "promote/tool.gen" and s.chain_of("Instance") == "promote/tool.gen"
    assert s.chain_of("Impl/a1") is None and s.parse("Impl/a1.part")[0].name == "Impl.part"  # recorded; a facet names a kind
    assert s.is_result("tool.check.result") and s.is_result("tool.verify/a1.result") and not s.is_result("tool.nope.result")
    assert s.recorded_in("promote/tool.gen", "Gen/x") and not s.recorded_in("judge/GenAnchored", "Gen/x") and s.recorded_in("judge/x", "Impl/a1")
    assert s.stack_target("self") == s.stack_target("version") == "Primitive/cvm" and s.stack_target("asp:record_hashfile") == "Primitive/asp.hashfile"
    # a view: a generated one has its own slot in its promote; another's reference is the file it is cut from
    assert s.chain_of("Impl/a1.part") == "promote/tool.gen" and s.view_reference("Impl/a1.part", "Impl/a1") == ("promote/tool.gen", "Impl/a1.part")
    assert s.view_reference("Contract/a1", "Model/m") == ("bless/Model/m", "Model/m") and s.knows("Contract/a1") and not s.knows("Impl/a1.todo")
    with pytest.raises(SpecError, match="its reference is that artifact's"):
        s.chain_of("Contract/a1")
    with pytest.raises(SpecError, match="names 'Spec/a' as the file it was cut from"):
        s.view_reference("Contract/a1", "Spec/a")
    with pytest.raises(SpecError, match="no companion judges yet"):
        s.chain_of("Impl/a1.todo")
    with pytest.raises(SpecError, match="of no kind"):
        s.chain_of("Nope/z")
    assert Specification.from_archive(s.archive()).sha256 == s.sha256 and Specification.from_archive(s.archive()).roots == s.roots


@pytest.mark.parametrize("old, new, error", [
    ("writes: [Gen, Instance, Impl.part]}", "writes: [Gen, Impl.part]}", "disagree on Instance"),
    ("by: tool.gen, at: \"project:gen/{name}\"}", "by: tool.nope, at: \"project:gen/{name}\"}", "not a declared command"),
    ("  Spec:      {per: file, content: digest, established: blessed, by: administrator,", "  Spec:      {per: file, content: digest, established: blessed, by: nobody,", "not a declared party"),
    ("content: bytes, established: recorded", "content: text, established: recorded", "content is 'text'"),
    ("view-of: Model, region: block}", "view-of: Spec, region: block}", "a region is cut from bytes"),
    ("reads: [Spec, Model], writes", "reads: [Nope], writes", "of no kind"),
])
def test_a_malformed_specification_is_refused(old, new, error):
    assert old in ARTIFACTS
    with pytest.raises(SpecError, match=error):
        Specification({"artifacts.yaml": ARTIFACTS.replace(old, new), "protocols.yaml": PROTOCOLS, "judgments.yaml": JUDGMENTS})


# ── the plan and the concretizer ─────────────────────────────────────────────


def test_a_projects_chains_and_plans_come_from_templates_and_the_instance_file(tmp_path):
    pr = Project(tmp_path)
    assert chains(pr.spec, pr.inst) == ["bless/Spec/a", "bless/Spec/b", "bless/Model/m", "bless/Tool/tool", "promote/tool.gen", "judge/Check",
                                        "judge/GenAnchored", "judge/Verified/a1", "judge/Aligned/a1"]  # Later has no protocol; b2 has no Impl
    p = plan(pr.spec, pr.inst, "promote/tool.gen")
    assert [(s.asp, s.target) for s in p.steps] == [("hashfile", "Spec/a"), ("hashfile", "Spec/b"), ("readfile", "Model/m"), ("hashfile", "Tool/tool"),
                                                    ("run_tool", "tool.gen.result"), ("record_hashfile", "Gen/x"), ("record_readfile", "Instance"),
                                                    ("record_readfile", "Impl/a1.part")]  # the file a view is cut from, recorded whole
    args = {s.target: s.args for s in p.steps}
    assert args["Spec/a"] == {"filepath": "/p/spec/a", "env_var": ""} and args["Instance"]["filepath"] == "/a/instance.yaml"
    assert args["tool.gen.result"] == {"exe_args": ["tool", "gen", "fast", "/p/spec:/a"]}  # a placeholder filled, a path list resolved
    assert p.manifest["ASP_FS_MAP"] == {"record_hashfile": "hashfile", "record_readfile": "readfile"}
    assert p.session["Session_Context"]["ASP_Comps"]["record_hashfile"] == "magic_appr"
    # a family: one instance per instance of its kind, with that component's values
    v = plan(pr.spec, pr.inst, "judge/Verified/a1")
    assert [(s.asp, s.target) for s in v.steps] == [("record_readfile", "Impl/a1"), ("read_part", "Impl/a1.part"), ("hashfile", "Gen/x"),
                                                    ("run_tool", "tool.verify/a1.result")]
    assert v.steps[0].args["filepath"] == "/p/impl/a1_a1.rs" and v.steps[3].args == {"exe_args": ["tool", "verify", "a1_a1"]}
    # a view is measured as the file it is cut from, read whole; its arguments name that file and what locates the region
    al = plan(pr.spec, pr.inst, "judge/Aligned/a1")
    assert [(s.asp, s.target) for s in al.steps] == [("read_block", "Contract/a1"), ("read_part", "Impl/a1.part"), ("hashfile", "Tool/tool")]
    assert al.steps[0].args == {"filepath": "/p/model/m", "env_var": "", "view_of": "Model/m", "part_def": "A_i"}
    assert al.steps[1].args == {"filepath": "/p/impl/a1_a1.rs", "env_var": "", "view_of": "Impl/a1"}
    assert al.manifest["ASP_FS_MAP"] == {"read_block": "readfile", "read_part": "readfile"}
    assert al.session["Session_Context"]["ASP_Comps"]["read_block"] == "block_region_appr"  # Impl.todo's region has no companion: left out
    with pytest.raises(SpecError, match="no protocol template yet"):
        plan(pr.spec, pr.inst, "judge/Later")
    with pytest.raises(SpecError, match="root project is not bound"):
        plan(Specification(pr.spec.files), pr.inst, "bless/Spec/a")


def test_a_concretized_protocol_conforms_and_a_changed_one_is_told_apart(tmp_path):
    pr = Project(tmp_path)
    assert len(pr.concretize()) == 9
    for chain in chains(pr.spec, pr.inst):
        proto = pr.proto(chain)
        assert proto.protocol_id == chain and Specification.from_archive(proto.specification).sha256 == pr.spec.sha256
        assert check_directory(pr.spec, pr.inst, proto) == []
    d = pr.out / "judge_Check"
    args = json.loads((d / "asp_args.json").read_text())
    args["hashfile"]["Spec/a"]["filepath"] = "/elsewhere/a"
    (d / "asp_args.json").write_text(json.dumps(args))
    assert check_directory(pr.spec, pr.inst, pr.proto("judge/Check")) == ["Spec/a: argument filepath is not what the instance file gives"]
    # the project gains a file: the old protocol no longer measures everything the template does
    pr.inst = Instance(pr.text.replace('"Spec": ["a", "b"]', '"Spec": ["a", "b", "c"]'))
    assert "Spec/c: the template measures it, and the protocol does not" in check_directory(pr.spec, pr.inst, pr.proto("promote/tool.gen"))


def test_a_protocol_cannot_measure_what_the_specification_lacks_or_record_what_it_should_judge(tmp_path, config, ledger):
    pr = Project(tmp_path)
    pr.concretize()
    d = pr.out / "judge_Check"

    def rewrite(old, new):
        for f in ("term.json", "asp_args.json", "session.json", "manifest.json"):
            (d / f).write_text((d / f).read_text().replace(old, new))

    rewrite("Spec/b", "Spec/zz/../Nope")  # still a Spec by its kind: fine for the guard, wrong for conformance
    rewrite("Tool/tool", "Nope/tool")
    with pytest.raises(SpecError, match="not declared in the specification: Nope/tool"):
        measure(ledger, config, pr, "judge/Check")
    pr.concretize("again")
    d = pr.out / "judge_Check"
    s = json.loads((d / "session.json").read_text())
    s["Session_Context"]["ASP_Comps"]["hashfile"] = "magic_appr"
    (d / "session.json").write_text(json.dumps(s))
    with pytest.raises(SpecError, match="Spec/a is measured under magic_appr, which judges nothing"):
        measure(ledger, config, pr, "judge/Check")


# ── goldens from several chains ──────────────────────────────────────────────


def test_a_judgment_reads_each_targets_golden_from_its_own_chain(tmp_path, config, ledger):
    pr = Project(tmp_path, stack=True)
    pr.concretize()
    heads = sanction(ledger, config, pr)
    promote(pr.client(), ledger, config, SUMM, pr.proto("promote/tool.gen"))
    m, a, comps = attest(pr.client(), ledger, config, SUMM, pr.proto("judge/Check"))
    assert m.specification is not None and a.specification == m.specification and m.protocol_id == "judge/Check"
    classes = by_class(ledger, m.bid, comps)
    assert (classes["Spec/a"], classes["tool.check.result"], classes["input:term"], classes["input:evidence"]) == (ANCHORING, RESULT, INTEGRITY, INTEGRITY)
    assert {classes[k] for k in ("self", "version", "asp:hashfile", "asp:run_tool")} == {STACK}
    v = a.verdict
    assert (v.passed, v.result, v.anchored, v.stack, v.protocol) == (True, "clean", True, "blessed", "conforms")
    prov = {(g.source, g.chain): g for g in a.golden_provenance}
    for t in ("Spec/a", "Spec/b", "Tool/tool"):
        assert prov[("blessing", f"bless/{t}")].ref == f"blessing/{heads[f'bless/{t}'].bid}" and prov[("blessing", f"bless/{t}")].targets == [t]
    assert prov[("blessing", "bless/Primitive/cvm")].targets == ["self", "version"] and prov[("live", None)].targets == ["tool.check.result"]
    # the run's own documents: their goldens come from its own archive, and no judgment protocol has a chain of its own
    assert prov[("request", None)].ref == f"bundle/{m.bid}" and len(prov[("request", None)].targets) == 4
    assert ledger.head_blessing("judge/Check") is None


def test_the_stack_is_judged_against_blessed_primitives(tmp_path, config, ledger):
    pr = Project(tmp_path, stack=True)
    pr.concretize()
    for c in ("bless/Spec/a", "bless/Spec/b", "bless/Tool/tool"):
        provision(ledger, config, pr, c)
    _m, a, comps = attest(pr.client(), ledger, config, SUMM, pr.proto("judge/Check"))
    assert (a.verdict.anchored, a.verdict.stack, a.verdict.passed) == (True, "unblessed", False)  # nobody has blessed the stack
    assert accepted(comps, classify(ledger, _m.bid, comps))
    for c in chains(pr.spec, pr.inst):
        if c.startswith("bless/Primitive/"):
            provision(ledger, config, pr, c)
    _m, a, _ = attest(pr.client(), ledger, config, SUMM, pr.proto("judge/Check"))
    assert a.verdict.stack == "blessed"
    _m, a, _ = attest(pr.client(drift={"asp:hashfile"}), ledger, config, SUMM, pr.proto("judge/Check"))  # a rebuilt ASP
    assert a.verdict.stack == "changed" and a.verdict.anchored and {f.cls for f in a.verdict.failing} == {STACK}


def test_a_judgment_follows_a_head_that_moves_and_a_missing_one_fails_its_target_only(tmp_path, config, ledger):
    pr = Project(tmp_path)
    pr.concretize()
    provision(ledger, config, pr, "bless/Spec/a")
    provision(ledger, config, pr, "bless/Tool/tool")
    m, a, comps = attest(pr.client(), ledger, config, SUMM, pr.proto("judge/Check"))
    assert not a.verdict.anchored and [f.targ_id for f in a.verdict.failing if f.cls == ANCHORING] == ["Spec/b"]
    assert ("missing", "bless/Spec/b", ["Spec/b"]) in [(g.source, g.chain, g.targets) for g in a.golden_provenance]
    provision(ledger, config, pr, "bless/Spec/b")
    m, a, comps = attest(pr.client(drift={"Spec/a"}), ledger, config, SUMM, pr.proto("judge/Check"))
    assert not a.verdict.anchored and [(f.targ_id, f.cls) for f in a.verdict.failing if f.cls == ANCHORING] == [("Spec/a", ANCHORING)]
    provision(ledger, config, pr, "bless/Spec/a", drift={"Spec/a"})  # the administrator re-blesses that one artifact
    _m, a2, _ = attest(pr.client(drift={"Spec/a"}), ledger, config, SUMM, pr.proto("judge/Check"))
    assert a2.verdict.anchored
    _m, a3, comps3 = attest(pr.client(drift={"Spec/a", "tool.check.result"}), ledger, config, SUMM, pr.proto("judge/Check"))
    assert a3.verdict.result == "failed" and not accepted(comps3, classify(ledger, _m.bid, comps3))


def test_what_is_declared_recorded_is_measured_and_never_judged(tmp_path, config, ledger):
    pr = Project(tmp_path)
    pr.concretize()
    promote(pr.client(), ledger, config, SUMM, pr.proto("promote/tool.gen"))
    m, a, comps = attest(pr.client(), ledger, config, SUMM, pr.proto("judge/Verified/a1"))
    assert by_class(ledger, m.bid, comps)["Impl/a1"] == RECORDED and a.verdict.anchored and a.verdict.result == "clean"
    assert ("recorded", "judge/Verified/a1", ["Impl/a1"]) in [(g.source, g.chain, g.targets) for g in a.golden_provenance]
    # an edit to developer code refuses nothing, although the same file's generated region is judged; an edit to generated code does
    m2, a2, _ = attest(pr.client(drift={"Impl/a1"}), ledger, config, SUMM, pr.proto("judge/Verified/a1"))
    assert a2.verdict.anchored and not [f for f in a2.verdict.failing if f.cls == ANCHORING]
    _rec, payload, _s = fetch_package(ledger, m2.bid)
    assert b"Impl/a1:v2" in [__import__("base64").b64decode(x) for x in payload[0]["RawEv"]]  # and the edited bytes are in the signed bundle
    m3, a3, _ = attest(pr.client(drift={"Gen/x"}), ledger, config, SUMM, pr.proto("judge/Verified/a1"))
    assert not a3.verdict.anchored


# ── views ───────────────────────────────────────────────────────────────────
# What a region companion cuts and compares is tested where it is written (asp-libs, region_appr). Here: which file a
# view is read as, and whose copy of it is the reference.


def test_a_view_is_judged_on_its_region_against_its_parents_reference(tmp_path, config, ledger):
    pr = Project(tmp_path)
    pr.concretize()
    heads = sanction(ledger, config, pr)
    _m, _a, _c, blessing, _why = promote(pr.client(), ledger, config, SUMM, pr.proto("promote/tool.gen"))
    m, a, comps = attest(pr.client(), ledger, config, SUMM, pr.proto("judge/Aligned/a1"))
    assert a.verdict.anchored and a.verdict.protocol == "conforms"
    assert by_class(ledger, m.bid, comps)["Contract/a1"] == ANCHORING
    prov = {g.chain: g for g in a.golden_provenance if g.source == "blessing"}
    # a view of a blessed file: the blessed file is its reference. A generated view: its own slot in the promote
    assert (prov["bless/Model/m"].ref, prov["bless/Model/m"].targets) == (f"blessing/{heads['bless/Model/m'].bid}", ["Contract/a1"])
    assert (prov["promote/tool.gen"].ref, prov["promote/tool.gen"].targets) == (f"blessing/{blessing.bundle_bid}", ["Impl/a1.part"])
    # the rest of the file changes (a neighbour's contract; developer code around the markers): the whole file is unsanctioned, the view holds
    _m, a2, _ = attest(pr.client(drift={"Model/m", "Impl/a1"}), ledger, config, SUMM, pr.proto("judge/Aligned/a1"))
    assert a2.verdict.anchored
    _m, whole, _ = attest(pr.client(drift={"Model/m"}), ledger, config, SUMM, pr.proto("bless/Model/m"))
    assert not whole.verdict.anchored
    # the region itself changes: refused, and the refusal names the region and the clause
    _m, a3, comps3 = attest(pr.client(drift={"Contract/a1"}), ledger, config, SUMM, pr.proto("judge/Aligned/a1"))
    failing = [f for f in a3.verdict.failing if f.cls == ANCHORING]
    assert [f.targ_id for f in failing] == ["Contract/a1"] and json.loads(failing[0].reason)["regions"][0]["clauses"] == {"case C1": "differs"}
    assert cli.readable(failing[0].reason) == "regions differ from the reference — R: case C1 differs"
    _m, a4, _ = attest(pr.client(drift={"Impl/a1.part"}), ledger, config, SUMM, pr.proto("judge/Aligned/a1"))
    assert [f.targ_id for f in a4.verdict.failing if f.cls == ANCHORING] == ["Impl/a1.part"]


def test_a_view_with_no_reference_is_refused_not_passed(tmp_path, config, ledger):
    pr = Project(tmp_path)
    pr.concretize()
    provision(ledger, config, pr, "bless/Tool/tool")  # the model is not blessed, and nothing was promoted
    _m, a, _ = attest(pr.client(), ledger, config, SUMM, pr.proto("judge/Aligned/a1"))
    failing = {f.targ_id: f.reason for f in a.verdict.failing if f.cls == ANCHORING}
    assert set(failing) == {"Contract/a1", "Impl/a1.part"} and all("no-reference-region" in r for r in failing.values())
    assert cli.readable(failing["Contract/a1"]) == "the reference holds no such region"
    missing = {g.chain: g.targets for g in a.golden_provenance if g.source == "missing"}
    assert (missing["bless/Model/m"], missing["promote/tool.gen"]) == (["Contract/a1"], ["Impl/a1.part"])


# ── audit ────────────────────────────────────────────────────────────────────


def test_an_audit_walks_from_a_verdict_to_both_copies_and_the_blessing_behind_the_reference(tmp_path, config, ledger):
    pr = Project(tmp_path)
    pr.concretize()
    heads = sanction(ledger, config, pr)
    pm, pa, _c, blessing, _why = promote(pr.client(), ledger, config, SUMM, pr.proto("promote/tool.gen"))
    m, a, _ = attest(pr.client(), ledger, config, SUMM, pr.proto("judge/Aligned/a1"))
    au = audit(ledger, a.bid, FakeCutter())
    assert au.holds and (au.judged, au.chain) == (f"bundle/{m.bid}", "judge/Aligned/a1") and au.reading["anchored"] is True
    t = {x.target: x for x in au.targets}
    assert set(t) == {"Contract/a1", "Impl/a1.part", "Tool/tool"}
    c = t["Contract/a1"]  # a view of a blessed file: judged as its own slot, against the blessed file's
    assert (c.judged.bundle, c.judged.slot) == (f"bundle/{m.bid}", "Contract/a1")
    assert (c.reference.bundle, c.reference.slot, c.reference.chain) == (f"bundle/{heads['bless/Model/m'].bid}", "Model/m", "bless/Model/m")
    assert c.reference.in_request and c.reference.source == "blessing" and c.verdict == "passed" and c.consistent
    assert (c.region.rule, c.region.of, c.region.arguments, c.region.clauses) == ("block", "Model/m", {"part_def": "A_i"}, {"case C1": "equal"})
    # the code-generation run this appraisal relies on read the same contract
    assert [(x.promote, x.chain, x.same) for x in c.translated] == [(f"blessing/{pm.bid}", "promote/tool.gen", True)]
    w = t["Impl/a1.part"]  # a generated view: against its slot in the promote, whose blessing names the appraisal it rests on
    assert (w.reference.bundle, w.reference.chain, w.reference.rests_on) == (f"bundle/{pm.bid}", "promote/tool.gen", [pa.bid]) and not w.translated
    assert t["Tool/tool"].equal is True and t["Tool/tool"].region is None
    with pytest.raises(LedgerError, match="an audit starts from an appraisal"):
        audit(ledger, m.bid, FakeCutter())
    with pytest.raises(LedgerError, match="is not a target of"):
        audit(ledger, a.bid, FakeCutter(), ["Spec/a"])


def test_an_audit_of_a_refusal_points_at_the_clause_and_at_both_copies(tmp_path, config, ledger):
    pr = Project(tmp_path)
    pr.concretize()
    sanction(ledger, config, pr)
    promote(pr.client(), ledger, config, SUMM, pr.proto("promote/tool.gen"))
    m, a, _ = attest(pr.client(drift={"Contract/a1"}), ledger, config, SUMM, pr.proto("judge/Aligned/a1"))
    au = audit(ledger, a.bid, FakeCutter(), ["Contract/a1"])
    (c,) = au.targets
    assert not au.holds and c.verdict == "refused" and c.consistent and c.region.clauses == {"case C1": "differs"}
    assert c.translated[0].same  # the reference run read the blessed contract; it is the working copy that moved
    spec = Specification.from_archive(ledger.blobs.specification_text(m))
    rule = cut_rule(spec, "Contract/a1", {"part_def": "A_i"})
    assert rule == ["gumbo", "A_i"] and cut_rule(spec, "Tool/tool", {}) is None
    assert clause_text(ledger, FakeCutter(), c.judged, rule, "case C1") == ["v2"] and clause_text(ledger, FakeCutter(), c.reference, rule, "case C1") == ["v1"]
    assert clause_text(ledger, FakeCutter(), c.judged, rule, "case Nope") is None


def test_an_audit_finds_a_contract_the_promote_never_translated(tmp_path, config, ledger):
    pr = Project(tmp_path)
    pr.concretize()
    sanction(ledger, config, pr)
    promote(pr.client(), ledger, config, SUMM, pr.proto("promote/tool.gen"))
    # the contract is changed and blessed; no code generation follows
    provision(ledger, config, pr, "bless/Model/m", drift={"region:Model/m"})
    m, a, _ = attest(pr.client(drift={"region:Model/m"}), ledger, config, SUMM, pr.proto("judge/Aligned/a1"))
    assert a.verdict.anchored  # the contract is the blessed one, and the woven code is the promote's
    au = audit(ledger, a.bid, FakeCutter())
    c = next(x for x in au.targets if x.target == "Contract/a1")
    assert c.verdict == "passed" and c.consistent and not au.holds
    assert [(x.same, x.clauses) for x in c.translated] == [(False, {"case C1": "differs"})]  # the woven code is of another contract


@pytest.mark.skipif(not os.path.isfile(os.path.join(CvmConfig().asp_bin, "region_cut")), reason="asp-libs region_cut not built")
def test_the_real_cutter_names_the_clause():
    cutter = RegionCut(os.path.join(CvmConfig().asp_bin, "region_cut"))
    ref = b"fn f() {\n  // BEGIN MARKER ENSURES\n  // case C1\n  a == b,\n  // case C2\n  c == d,\n  // END MARKER ENSURES\n}\n"
    cur = ref.replace(b"c == d,", b"c != d,").replace(b"fn f()", b"fn g()")
    assert [(r["name"], [k for k, _l in r["clauses"]]) for r in cutter.cut(["markers"], ref)] == [("ENSURES", ["case C1", "case C2"])]
    assert cutter.diff(["markers"], ref.replace(b"fn f()", b"fn g()"), ref) == []
    (d,) = cutter.diff(["markers"], cur, ref)
    assert (d["region"], d["clauses"]) == ("ENSURES", {"case C2": "differs"})
    model = b"package M {\n  part def A_i :> T {\n    language \"GUMBO\" /*{\n      compute\n        assume A1 \"r\" :\n          p <= 2;\n    }*/\n  }\n}\n"
    (d,) = cutter.diff(["gumbo", "A_i"], model.replace(b"p <= 2", b"p <= 3"), model)
    assert d["clauses"] == {"assume A1": "differs"}
    with pytest.raises(LedgerError, match="region cutter is not at"):
        RegionCut("/nonexistent/region_cut").cut(["markers"], ref)


# ── conformance ──────────────────────────────────────────────────────────────


def test_conformance_is_the_tools_statement_about_the_protocol_that_ran(tmp_path, config, ledger):
    pr = Project(tmp_path, stack=True)
    pr.concretize()
    sanction(ledger, config, pr)
    m, a, comps = attest(pr.client(), ledger, config, SUMM, pr.proto("judge/Check"))
    # no code-generation run has recorded an instance file: there is nothing to check the arguments against
    assert a.verdict.protocol == "unchecked" and not a.verdict.passed and accepted(comps, classify(ledger, m.bid, comps))
    _pm, _pa, _c, blessing, _why = promote(pr.client(), ledger, config, SUMM, pr.proto("promote/tool.gen"))
    assert blessing is not None
    m, a, _ = attest(pr.client(), ledger, config, SUMM, pr.proto("judge/Check"))
    assert (a.verdict.protocol, a.verdict.protocol_instance, a.verdict.passed) == ("conforms", f"blessing/{blessing.bundle_bid}", True)
    assert check_bundle(ledger, m).status == "conforms"
    # a protocol that measures one file from somewhere else still runs, and still matches the blessed digest; the tool says it differs
    d = pr.out / "judge_Check"
    (d / "asp_args.json").write_text((d / "asp_args.json").read_text().replace("/p/spec/b", "/tmp/spec/b"))
    m2, a2, comps2 = attest(pr.client(), ledger, config, SUMM, pr.proto("judge/Check"))
    assert a2.verdict.anchored and a2.verdict.protocol == "differs" and not a2.verdict.passed
    assert a2.verdict.protocol_differences == ["Spec/b: argument filepath is not what the instance file gives"]
    assert accepted(comps2, classify(ledger, m2.bid, comps2)) and not accepted(comps2, classify(ledger, m2.bid, comps2), strict=True, conforms=False)


# ── the promote ──────────────────────────────────────────────────────────────


def test_a_promote_advances_on_a_clean_exit_and_a_conforming_run_and_on_nothing_else(tmp_path, config, ledger):
    pr = Project(tmp_path)
    pr.concretize()
    p = pr.proto("promote/tool.gen")
    m0 = measure(ledger, config, pr, "promote/tool.gen")
    with pytest.raises(LedgerError, match="becomes the reference only when"):
        bless(ledger, config, m0.bid)
    # nothing it read is blessed, and one input drifted: it advances all the same
    m, a, comps, blessing, _why = promote(pr.client(drift={"Spec/a"}), ledger, config, SUMM, p)
    assert (a.verdict.result, a.verdict.anchored, a.verdict.protocol) == ("clean", False, "conforms")
    assert blessing is not None and blessing.rests_on == [a.bid] and ledger.head_blessing("promote/tool.gen").bundle_bid == m.bid
    assert by_class(ledger, m.bid, comps)["Gen/x"] == RECORDED and "Gen/x" not in [f.targ_id for f in a.verdict.failing]
    # a command that fails: recorded, not the reference
    m2, a2, _c, blessing2, why2 = promote(pr.client(drift={"tool.gen.result"}), ledger, config, SUMM, p)
    assert a2.verdict.result == "failed" and blessing2 is None and ledger.head_blessing("promote/tool.gen").bundle_bid == m.bid
    assert why2 == "a command did not exit cleanly"
    # a clean, conforming run that the release's own check refuses: also not the reference
    m3, _a, _c, blessing3, why3 = promote(pr.client(), ledger, config, SUMM, p, check=lambda: "the instance file is stale")
    assert blessing3 is None and why3 == "the instance file is stale" and ledger.head_blessing("promote/tool.gen").bundle_bid == m.bid
    # sanctioned is a comparison made afterwards, and blessing may follow
    assert {t: eq for t, _c, _h, eq in in_sync(ledger, "promote/tool.gen")} == {"Spec/a": False, "Spec/b": False, "Model/m": False, "Tool/tool": False}
    sanction(ledger, config, pr, drift={"Spec/a"})
    assert all(eq for _t, _c, _h, eq in in_sync(ledger, "promote/tool.gen")) and ledger.head_blessing("promote/tool.gen").bundle_bid == m.bid
    with pytest.raises(LedgerError, match="is not a promote"):
        promote(pr.client(), ledger, config, SUMM, pr.proto("judge/Check"))


def test_a_promote_whose_arguments_do_not_match_its_own_instance_file_is_rerun(tmp_path, config, ledger):
    # before any code generation the instance file knows the layout only: the first run records nothing it could be checked against
    pr = Project(tmp_path, generated=False)
    pr.concretize("first")
    assert [s.target for s in plan(pr.spec, pr.inst, "promote/tool.gen").steps] == ["Spec/a", "Spec/b", "Model/m", "Tool/tool", "tool.gen.result"]
    m, a, _c, blessing, why = promote(pr.client(), ledger, config, SUMM, pr.proto("promote/tool.gen"))
    assert a.verdict.result == "clean" and a.verdict.protocol == "unchecked" and blessing is None and "does not conform (unchecked)" in why
    # the instance file derived from that run's reports; the protocol filled in again; the same code generation, recorded in full
    pr.set_instance()
    pr.concretize("second")
    m, a, _c, blessing, why = promote(pr.client(), ledger, config, SUMM, pr.proto("promote/tool.gen"))
    assert a.verdict.protocol == "conforms" and a.verdict.protocol_instance == f"bundle/{m.bid}" and blessing is not None
    # the architecture changes: this run writes Gen/y too, and records an instance file that says so
    grown = instance_text(gen=("x", "y"))
    m2, a2, _c, blessing2, why2 = promote(pr.client(text=grown), ledger, config, SUMM, pr.proto("promote/tool.gen"))
    assert a2.verdict.result == "clean" and a2.verdict.protocol == "differs" and blessing2 is None
    assert a2.verdict.protocol_differences == ["Gen/y: the template measures it, and the protocol does not"]
    assert ledger.head_blessing("promote/tool.gen").bundle_bid == m.bid  # a stale list is a nonconforming run, not a reference
    pr.set_instance(gen=("x", "y"))
    pr.concretize("third")
    m3, a3, _c, blessing3, _why = promote(pr.client(), ledger, config, SUMM, pr.proto("promote/tool.gen"))
    assert blessing3 is not None and ledger.head_blessing("promote/tool.gen").bundle_bid == m3.bid
    # generated code is anchored to that reference, whichever id measured it there
    _m, a4, _ = attest(pr.client(), ledger, config, SUMM, pr.proto("judge/GenAnchored"))
    assert a4.verdict.anchored and a4.verdict.protocol == "conforms"
    assert a4.verdict.protocol_instance == f"blessing/{m3.bid}"  # it measures the instance file too, and is checked against the reference's copy
    _m, a5, _ = attest(pr.client(drift={"Gen/y"}), ledger, config, SUMM, pr.proto("judge/GenAnchored"))
    assert [(f.targ_id, f.cls) for f in a5.verdict.failing if f.cls == ANCHORING] == [("Gen/y", ANCHORING)]


# ── overrides, refusals, the archive ─────────────────────────────────────────


def test_against_names_a_reference_per_chain(tmp_path, config, ledger):
    pr = Project(tmp_path)
    pr.concretize()
    heads = sanction(ledger, config, pr)
    newer = provision(ledger, config, pr, "bless/Spec/a", drift={"Spec/a"})
    m = measure(ledger, config, pr, "judge/Check")
    a, _ = appraise(pr.client(), ledger, config, SUMM, m.bid)
    assert not a.verdict.anchored  # the head of bless/Spec/a has moved on
    a2, _ = appraise(pr.client(), ledger, config, SUMM, m.bid, against=[f"bless/Spec/a={heads['bless/Spec/a'].bid}"])
    assert a2.verdict.anchored and f"bundle/{heads['bless/Spec/a'].bid}" in [g.ref for g in a2.golden_provenance]
    with pytest.raises(LedgerError, match="is of protocol bless/Spec/a, not bless/Spec/b"):
        appraise(pr.client(), ledger, config, SUMM, m.bid, against={"bless/Spec/b": newer.bid})
    with pytest.raises(LedgerError, match="--against names bless/Nope/x, which no target"):
        appraise(pr.client(), ledger, config, SUMM, m.bid, against=[f"bless/Nope/x={newer.bid}"])
    with pytest.raises(LedgerError, match="its own reference"):
        appraise(pr.client(), ledger, config, SUMM, heads["bless/Spec/b"].bid)


def test_resolution_reads_the_archived_specification_not_the_one_on_disk(tmp_path, config, ledger):
    pr = Project(tmp_path)
    pr.concretize()
    sanction(ledger, config, pr)
    m = measure(ledger, config, pr, "judge/Check")
    (pr.out / "specification.json").write_text("{}")  # the release moves on
    _rec, payload, _session = fetch_package(ledger, m.bid)
    goldens, prov = resolve_goldens(ledger, m, payload, SUMM)
    assert {"Spec/a", "Spec/b", "Tool/tool"} <= set(goldens) and len([g for g in prov if g.source == "blessing"]) == 3


# ── the CLI and merging ──────────────────────────────────────────────────────


def test_cli_concretizes_promotes_judges_and_checks(tmp_path, config, ledger, monkeypatch, capsys):
    pr = Project(tmp_path)
    spec_dir = tmp_path / "spec"
    spec_dir.mkdir()
    for name, text in pr.spec.files.items():
        (spec_dir / name).write_text(text)
    (tmp_path / "instance.yaml").write_text(pr.text)
    monkeypatch.setattr(cli, "_client", lambda: pr.client())
    monkeypatch.setattr(cli, "_summarizer", lambda: SUMM)
    monkeypatch.setenv("CVM_LEDGER_DIR", config.ledger_dir)
    monkeypatch.setenv("CVM_LEDGER_STATE_DIR", config.state_dir)
    monkeypatch.setenv("CVM_LEDGER_VERIFY_KEY", "/nonexistent.pem")
    out_dir = str(tmp_path / "protocols")
    assert cli.main(["concretize", "--spec", str(spec_dir), "--instance", str(tmp_path / "instance.yaml"),
                     "--root", "project=/p", "--root", "assurance=/a", "-o", out_dir]) == 0
    assert "9 protocols" in capsys.readouterr().out
    p = lambda c: f"{out_dir}/{directory_of(c)}"  # noqa: E731
    assert cli.main(["conforms", p("judge/Check"), "--instance", str(tmp_path / "instance.yaml")]) == 0
    assert "protocol conforms" in capsys.readouterr().out
    assert cli.main(["promote", p("promote/tool.gen")]) == 0  # nothing is blessed: it advances all the same
    out = capsys.readouterr().out
    assert "verdict: accepted (" in out and "result clean; not anchored; protocol conforms" in out
    assert "(not counted) [anchoring] Spec/a, Spec/b, Model/m, Tool/tool" in out and "reference of promote/tool.gen advanced: blessing/" in out
    assert cli.main(["in-sync", "promote/tool.gen"]) == 1
    assert "NOT in sync (0 of 4 inputs" in capsys.readouterr().out
    assert cli.main(["provision", p("promote/tool.gen")]) == 2  # measure-then-bless is not how a promote advances
    assert "becomes the reference only when" in capsys.readouterr().err
    for c in ("bless/Spec/a", "bless/Spec/b", "bless/Model/m", "bless/Tool/tool"):
        assert cli.main(["provision", p(c)]) == 0
    capsys.readouterr()
    assert cli.main(["attest", p("judge/Check")]) == 0
    out = capsys.readouterr().out
    assert "verdict: accepted (" in out and "anchored; protocol conforms; stack unblessed" in out and "(not counted) [stack]" in out
    assert cli.main(["attest", p("judge/Check"), "--strict"]) == 1  # the stack has no blessed primitives here
    bid = capsys.readouterr().out.splitlines()[0]
    assert cli.main(["conforms", bid]) == 0 and "protocol conforms (instance file of blessing/" in capsys.readouterr().out
    # audit: from an appraisal to both copies and the blessing behind the reference
    monkeypatch.setattr(cli, "_cutter", lambda: FakeCutter())
    assert cli.main(["attest", p("judge/Aligned/a1")]) == 0
    aligned = capsys.readouterr().out.splitlines()[1]
    assert cli.main(["audit", aligned, "--clause", "case C1", "--out", str(tmp_path / "copies")]) == 0
    out = capsys.readouterr().out
    assert "Contract/a1: passed" in out and "the reference of bless/Model/m, blessed" in out and "1 of 1 clauses equal" in out
    assert "read this same region" in out and "which rests on appraisal bundle/" in out and "the evidence holds for every audited target" in out
    assert "--- Contract/a1: case C1, as reference" in out and (tmp_path / "copies" / "Contract_a1.reference").read_bytes() == b"Model/m:v1"
    monkeypatch.setattr(cli, "_client", lambda: pr.client(drift={"Impl/a1.part"}))
    assert cli.main(["attest", p("judge/Aligned/a1")]) == 1
    refused = capsys.readouterr().out.splitlines()[1]
    assert cli.main(["audit", refused, "--target", "Impl/a1.part"]) == 1
    out = capsys.readouterr().out
    assert "Impl/a1.part: refused" in out and "case C1: differs" in out and "does NOT hold" in out
    assert cli.main(["audit", refused, "--json"]) == 1
    as_json = {t["target"]: t for t in json.loads(capsys.readouterr().out)["targets"]}
    assert as_json["Impl/a1.part"]["region"]["clauses"] == {"case C1": "differs"} and as_json["Contract/a1"]["verdict"] == "passed"
    monkeypatch.setattr(cli, "_client", lambda: pr.client(drift={"tool.gen.result"}))
    assert cli.main(["promote", p("promote/tool.gen")]) == 1
    out = capsys.readouterr().out
    assert "[result] tool.gen.result" in out and "not advanced: a command did not exit cleanly" in out


def test_bundles_merge_with_their_specification_and_their_reading_is_derived_again(tmp_path, config, ledger):
    pr = Project(tmp_path)
    pr.concretize()
    sanction(ledger, config, pr)
    promote(pr.client(), ledger, config, SUMM, pr.proto("promote/tool.gen"))
    m, a, _ = attest(pr.client(), ledger, config, SUMM, pr.proto("judge/Check"))
    m2, a2, _ = attest(pr.client(drift={"Spec/a"}), ledger, config, SUMM, pr.proto("judge/Check"))
    cfg_c = LedgerConfig(ledger_dir=str(tmp_path / "c"), state_dir=str(tmp_path / "c-state"), password="unused",
                         appraiser_id="ap-cccccccc", verify_key_path="/nonexistent.pem")
    c = FileLedger(cfg_c.ledger_dir)
    rep = sync(ledger, c, ingest=Ingest(pr.client(), SUMM, cfg_c))
    assert rep.ok, rep.lines()
    assert c.get(a.bid) == a and Specification.from_archive(c.blobs.specification_text(c.get(m.bid))).sha256 == pr.spec.sha256
    look = lambda bid: ledger.get(bid)  # noqa: E731
    check_record(a2, ledger, look, SUMM)
    for field, value in (("anchored", True), ("stack", "blessed"), ("protocol", "differs")):  # a record that claims what its package does not give
        forged = a2.model_copy(update={"verdict": a2.verdict.model_copy(update={field: value})})
        with pytest.raises(LedgerError, match="verdict's reading|protocol's conformance|not what the summarizer reads"):
            check_record(forged, ledger, look, SUMM)
