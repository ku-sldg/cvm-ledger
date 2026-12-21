#!/usr/bin/env python3
"""Protocol directories for the isolette example (docs/hamr_kinds_mapping.md
§2–§3), written from the SysML tree and the codegen report. No goldens: the
ledger takes them from the reference bundle. Paths are this machine's."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cvm_ledger.copland import with_asp_targids  # noqa: E402

WS = Path(os.environ.get("CVM_WS", Path.home() / "Claude_workspace"))
ISL = WS / "INSPECTA-models" / "isolette"
SYSML = ISL / "sysml"
MICROKIT = ISL / "hamr" / "microkit"
REPORT = MICROKIT / "reporting" / "codegen_report_sysml.json"
ATT_REPORT = MICROKIT / "attestation" / "sysml_attestation_report.json"
SYSML_LIBS = WS / "sysml-aadl-libraries"
SIREUM_JAR = Path(os.environ.get("ISOLETTE_SIREUM_HOME", Path.home() / "Applications" / "Sireum")) / "bin" / "sireum.jar"  # the one bin/sireum runs
OUT = Path(__file__).resolve().parent / "protocols"

EXTEND = {"FWD": {"FWD": "EXTEND", "_BODY": 1, "EvInSig": "NONE"}, "ATTRS": []}
REPLACE = {"FWD": {"FWD": "REPLACE", "_BODY": 1}, "ATTRS": []}
SIG_T = {"FWD": {"FWD": "EXTEND", "_BODY": 1, "EvInSig": "ALL"}, "ATTRS": []}
MEASURERS = ["readfile", "hashfile", "hashfile_many", "run_command_hamr"]
COMPS = {"readfile": "goldenbytes_appr", "hashfile": "goldenbytes_appr",
         "hashfile_many": "hashfile_many_appr", "run_command_hamr": "run_command_hamr_appr", "sig": "sig_appr"}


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
    def __init__(self, pid: str, name: str, description: str):
        self.pid, self.name, self.description = pid, name, description
        self.nodes: list = []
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
        d = OUT / self.pid
        d.mkdir(parents=True, exist_ok=True)
        (d / "term.json").write_text(json.dumps(term, indent=2) + "\n")
        (d / "asp_args.json").write_text(json.dumps({a: with_asp_targids(t) for a, t in self.args.items()}, indent=2) + "\n")
        (d / "session.json").write_text(json.dumps(session, indent=2) + "\n")
        (d / "manifest.json").write_text(json.dumps({"ASPS": asps, "ASP_FS_MAP": {}, "POLICY": []}, indent=2) + "\n")
        (d / "meta.json").write_text(json.dumps({"name": self.name, "description": self.description}, indent=2) + "\n")


def model_files() -> list:
    return sorted(p.name for p in SYSML.glob("*.sysml"))


def model_inputs(p: Protocol) -> list:
    return [p.target("readfile", f"SysModel/{f}", {"filepath": str(SYSML / f), "env_var": ""}) for f in model_files()]


def tool_inputs(p: Protocol) -> list:
    return [p.target("hashfile", "Env.HamrVersion", {"filepath": str(SIREUM_JAR), "env_var": ""}),
            p.target("hashfile_many", "Env.SysmlLibs", {"root": str(SYSML_LIBS), "walk_dirs": ["."], "walk_suffix": ".sysml"})]


def report_outputs() -> dict:
    """The report's overwrittenIfExists paths, split into the §3 facets; a path the tree lacks is dropped."""
    res = dict(json.loads(REPORT.read_text())["reports"]["entries"])["KEY_TOOL_REPORT"]["resources"]
    owned = sorted(r["path"] for r in res if r["overwrittenIfExists"] and (MICROKIT / r["path"]).is_file())
    system = [p for p in owned if p.endswith(".system") or p.endswith(".schedule.xml")]
    data = [p for p in owned if p.startswith("crates/data/")]
    rest = [p for p in owned if p not in system and p not in data]
    return {"GenCode": rest, "GenCode.microkit_system": system, "GenCode.data": data}


def gen_outputs(p: Protocol) -> list:
    out = [p.target("hashfile", "CodegenReport", {"filepath": str(REPORT), "env_var": ""}),
           p.target("hashfile", "Attestation.report", {"filepath": str(ATT_REPORT), "env_var": ""})]
    for targ, files in report_outputs().items():
        out.append(p.target("hashfile_many", targ, {"root": str(MICROKIT), "files": files}))
    return out


def codegen_cmd() -> list:
    return ["hamr", "sysml", "codegen", "--package-name", "isolette", "--platform", "Microkit",
            "--runtime-monitoring", "--no-proyek-ive", "--workspace-root-dir", str(SYSML),
            "--sourcepath", f"{SYSML}:{SYSML_LIBS}", "--system-name", "Isolette::Isolette_Single_Sensor",
            "--output-dir", str(ISL / "hamr"), "--sel4-output-dir", str(MICROKIT), str(SYSML / "Isolette.sysml")]


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    for f in model_files():
        p = Protocol(f"model_{f.removesuffix('.sysml')}", f"model({f})", f"Stage 1 sanction: the whole bytes of {f}, blessed by the administrator at review.")
        p.write(p.target("readfile", f"SysModel/{f}", {"filepath": str(SYSML / f), "env_var": ""}))
    p = Protocol("tools_HamrVersion", "tools(Env.HamrVersion)", "Stage 1 sanction: the HAMR tool identity, the Sireum jar.")
    p.write(p.target("hashfile", "Env.HamrVersion", {"filepath": str(SIREUM_JAR), "env_var": ""}))
    p = Protocol("tools_SysmlLibs", "tools(Env.SysmlLibs)", "Stage 1 sanction: the SysML library files codegen elaborates against.")
    p.write(p.target("hashfile_many", "Env.SysmlLibs", {"root": str(SYSML_LIBS), "walk_dirs": ["."], "walk_suffix": ".sysml"}))

    p = Protocol("codegen", "codegen", "Stage 2 sanction: measure the model and tool inputs, run HAMR codegen in place, measure its reported outputs; one signature.")
    run = p.target("run_command_hamr", "codegen", {"exe_args": codegen_cmd()})
    p.write(chain(model_inputs(p) + tool_inputs(p) + [run] + gen_outputs(p)))

    p = Protocol("gencode", "gencode", "Stage 2 judgment GenCodeAnchored: the codegen outputs, no tool run.")
    p.write(chain(gen_outputs(p)))

    p = Protocol("tipe", "tipe", "Stage 4 judgment ModelWellFormed: the model and tool inputs, then HAMR's type checker; its exit code is the verdict.")
    run = p.target("run_command_hamr", "tipe", {"exe_args": ["hamr", "sysml", "tipe", "--sourcepath", f"{SYSML}:{SYSML_LIBS}"]})
    p.write(chain(model_inputs(p) + tool_inputs(p) + [run]))

    for d in sorted(OUT.iterdir()):
        n = sum(len(t) for t in json.loads((d / "asp_args.json").read_text()).values())
        print(f"{d.name}: {n} targets")


if __name__ == "__main__":
    main()
