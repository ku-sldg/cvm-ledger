#!/usr/bin/env python3
"""Protocol directories for the isolette example, one per chain of
artifacts.yaml (docs/artifact_ontology.md §4): a bless/ protocol per blessed
input, the promote of hamr.codegen, and the judgment protocols. Target ids
are the ontology's artifact ids; the ledger resolves each one's golden
through the ontology, so no directory holds a golden and no judgment
protocol repeats a sanction. Hand-written stand-in for the compiler: the
file lists come from the codegen report, the paths are this machine's."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cvm_ledger.copland import with_asp_targids  # noqa: E402
from cvm_ledger.ontology import Ontology  # noqa: E402

WS = Path(os.environ.get("CVM_WS", Path.home() / "Claude_workspace"))
ISL = WS / "INSPECTA-models" / "isolette"
SYSML = ISL / "sysml"
MICROKIT = ISL / "hamr" / "microkit"
REPORT = MICROKIT / "reporting" / "codegen_report_sysml.json"
ATT_REPORT = MICROKIT / "attestation" / "sysml_attestation_report.json"
SYSML_LIBS = WS / "sysml-aadl-libraries"
SIREUM_JAR = Path(os.environ.get("ISOLETTE_SIREUM_HOME", Path.home() / "Applications" / "Sireum")) / "bin" / "sireum.jar"  # the one bin/sireum runs
HERE = Path(__file__).resolve().parent
OUT = HERE / "protocols"
ONTOLOGY = Ontology.load(HERE / "artifacts.yaml")

EXTEND = {"FWD": {"FWD": "EXTEND", "_BODY": 1, "EvInSig": "NONE"}, "ATTRS": []}
REPLACE = {"FWD": {"FWD": "REPLACE", "_BODY": 1}, "ATTRS": []}
SIG_T = {"FWD": {"FWD": "EXTEND", "_BODY": 1, "EvInSig": "ALL"}, "ATTRS": []}
MEASURERS = ["readfile", "hashfile", "hashfile_many", "run_command_hamr"]
COMPS = {"readfile": "goldenbytes_appr", "hashfile": "goldenbytes_appr",
         "hashfile_many": "hashfile_many_appr", "run_command_hamr": "run_command_hamr_appr", "sig": "sig_appr"}
# Recording ids: the same binaries under the always-pass companion, for what a
# promote itself writes. Measured and signed, judged against nothing: the head
# they would be compared with is the one they are about to replace.
RECORDING = {"record_readfile": "readfile", "record_hashfile": "hashfile", "record_hashfile_many": "hashfile_many"}
COMPS.update(dict.fromkeys(RECORDING, "magic_appr"))


def aspc(asp_id: str, targ: str) -> dict:
    return {"TERM_CONSTRUCTOR": "asp", "TERM_BODY": {"ASP_CONSTRUCTOR": "ASPC", "ASP_BODY": {"ASP_ID": asp_id, "ASP_TARG_ID": targ}}}


def chain(terms: list) -> dict:
    """bseq both_paths, nested to the left. bseq runs its branches in order, so
    inputs, the tool run and outputs are sequenced by position; lseq would
    hand one measurement's evidence to the next, which an EXTEND/InNone ASP
    does not accept."""
    t = terms[0]
    for u in terms[1:]:
        t = {"TERM_CONSTRUCTOR": "bseq", "TERM_BODY": ["both_paths", t, u]}
    return t


class Protocol:
    def __init__(self, chain_id: str, description: str):
        self.chain_id, self.description = chain_id, description
        self.args: dict = {}

    def target(self, asp_id: str, targ: str, args: dict) -> dict:
        self.args.setdefault(asp_id, {})[targ] = args
        return aspc(asp_id, targ)

    def write(self, term: dict) -> None:
        asps = sorted({a for a in self.args} | {"sig", "sig_appr"} | {COMPS[a] for a in self.args})
        session = {"Session_Plc": "P0", "Plc_Mapping": {}, "PubKey_Mapping": {},
                   "Session_Context": {"ASP_Types": {**{a: EXTEND for a in self.args}, "sig": SIG_T,
                                                     **{COMPS[a]: REPLACE for a in list(self.args) + ["sig"]}},
                                       "ASP_Comps": {a: COMPS[a] for a in list(self.args) + ["sig"]}}}
        ONTOLOGY.check_protocol(self.chain_id, [(a, t) for a, targets in self.args.items() for t in targets], COMPS)
        d = OUT / self.chain_id.replace("/", "_")  # the chain id holds slashes; meta.json carries it
        d.mkdir(parents=True, exist_ok=True)
        (d / "term.json").write_text(json.dumps(term, indent=2) + "\n")
        (d / "asp_args.json").write_text(json.dumps({a: with_asp_targids(t) for a, t in self.args.items()}, indent=2) + "\n")
        (d / "session.json").write_text(json.dumps(session, indent=2) + "\n")
        fs_map = {a: RECORDING[a] for a in self.args if a in RECORDING}  # an id the manifest maps to another's binary
        (d / "manifest.json").write_text(json.dumps({"ASPS": asps, "ASP_FS_MAP": fs_map, "POLICY": []}, indent=2) + "\n")
        (d / "meta.json").write_text(json.dumps({"id": self.chain_id, "ontology": "../../artifacts.yaml",
                                                 "description": self.description}, indent=2) + "\n")


def model_files() -> list:
    return sorted(p.name for p in SYSML.glob("*.sysml"))


def model_inputs(p: Protocol) -> list:
    return [p.target("readfile", f"SysModel/{f}", {"filepath": str(SYSML / f), "env_var": ""}) for f in model_files()]


def jar(p: Protocol) -> dict:
    return p.target("hashfile", "Tool/hamr", {"filepath": str(SIREUM_JAR), "env_var": ""})


def libs(p: Protocol) -> dict:
    return p.target("hashfile_many", "SysLib/hamr-aadl", {"root": str(SYSML_LIBS), "walk_dirs": ["."], "walk_suffix": ".sysml"})


def report_outputs() -> dict:
    """The files HAMR overwrites, by the ontology's three GenCode artifacts; a path the tree lacks is dropped."""
    res = dict(json.loads(REPORT.read_text())["reports"]["entries"])["KEY_TOOL_REPORT"]["resources"]
    owned = sorted(r["path"] for r in res if r["overwrittenIfExists"] and (MICROKIT / r["path"]).is_file())
    system = [p for p in owned if p in ("microkit.system", "monitor.microkit.system")]
    data = [p for p in owned if p.startswith("crates/data/src/")]
    rest = [p for p in owned if p not in system and p not in data]
    return {"GenCode/rest": rest, "GenCode/system": system, "GenCode/data": data}


def gen_sets(p: Protocol, recorded: bool = False) -> list:
    """The generated file sets: judged in a judgment, recorded in the promote that writes them."""
    many = "record_hashfile_many" if recorded else "hashfile_many"
    return [p.target(many, targ, {"root": str(MICROKIT), "files": files}) for targ, files in report_outputs().items()]


def reports(p: Protocol) -> list:
    """HAMR's two reports, whole, recorded by the promote: the instance data is
    derived from this copy. No judgment measures them again: a 700 KB file as
    bytes beside its golden is more than the evidence tools take by default."""
    return [p.target("record_readfile", "CodegenReport", {"filepath": str(REPORT), "env_var": ""}),
            p.target("record_readfile", "Attestation/report", {"filepath": str(ATT_REPORT), "env_var": ""})]


def codegen_cmd() -> list:
    return ["hamr", "sysml", "codegen", "--package-name", "isolette", "--platform", "Microkit",
            "--runtime-monitoring", "--no-proyek-ive", "--workspace-root-dir", str(SYSML),
            "--sourcepath", f"{SYSML}:{SYSML_LIBS}", "--system-name", "Isolette::Isolette_Single_Sensor",
            "--output-dir", str(ISL / "hamr"), "--sel4-output-dir", str(MICROKIT), str(SYSML / "Isolette.sysml")]


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    for f in model_files():
        p = Protocol(f"bless/SysModel/{f}", f"Sanction: the whole bytes of {f}, blessed by the administrator at review.")
        p.write(p.target("readfile", f"SysModel/{f}", {"filepath": str(SYSML / f), "env_var": ""}))
    p = Protocol("bless/Tool/hamr", "Sanction: the HAMR tool, the Sireum jar.")
    p.write(jar(p))
    p = Protocol("bless/SysLib/hamr-aadl", "Sanction: the SysML library files the model imports.")
    p.write(libs(p))

    p = Protocol("promote/hamr.codegen", "Promote: the model, the libraries and the tool, then HAMR codegen in place, "
                 "then what it generated; one signature. It becomes the reference when HAMR exits cleanly, and on nothing "
                 "else: whether its inputs were blessed is reported, not required. Outputs are recorded, not judged.")
    run = p.target("run_command_hamr", "hamr.codegen.result", {"exe_args": codegen_cmd()})
    p.write(chain(model_inputs(p) + [libs(p), jar(p), run] + reports(p) + gen_sets(p, recorded=True)))

    p = Protocol("judge/GenCodeAnchored", "Judgment: the generated code on disk is what the last promote produced.")
    p.write(chain(gen_sets(p)))

    p = Protocol("judge/ModelWellFormed", "Judgment: the model and libraries type-check under the blessed HAMR; "
                 "the type checker's exit code is the result.")
    run = p.target("run_command_hamr", "hamr.tipe.result", {"exe_args": ["hamr", "sysml", "tipe", "--sourcepath", f"{SYSML}:{SYSML_LIBS}"]})
    p.write(chain(model_inputs(p) + [libs(p), jar(p), run]))

    for d in sorted(OUT.iterdir()):
        n = sum(len(t) for t in json.loads((d / "asp_args.json").read_text()).values())
        print(f"{json.loads((d / 'meta.json').read_text())['id']}: {n} targets")


if __name__ == "__main__":
    main()
