#!/usr/bin/env python3
"""Derive a project's instance file from its layout and from HAMR's reports.

The tool of this HAMR release that answers "which concrete things does this
project have of each kind of artifacts.yaml" (docs/artifact_ontology.md §4).
Before any code generation it knows the model files. After one it also knows,
from the codegen and attestation reports, the components, which have a Rust
implementation and which a contract, the clauses, the generated files and the
files written once for people. The output is a function of its inputs: the
same reports give the same file, so a derivation can be repeated and compared.

    derive_instance.py --project <dir> --param project=isolette --param system=… -o instance.yaml
    derive_instance.py --project <dir> … --check instance.yaml      # exit 1 if a fresh derivation differs
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import yaml

MICROKIT = "hamr/microkit"
CODEGEN_REPORT = f"{MICROKIT}/reporting/codegen_report_sysml.json"
ATTESTATION_REPORT = f"{MICROKIT}/attestation/sysml_attestation_report.json"
HEADER = """# Instance file: what this project has of each kind of the specification.
# Derived by derive_instance.py from the project's layout and HAMR's reports.
# Nobody approves it; a code-generation run records it. Do not edit.

"""


def derive(project: Path, parameters: dict, libraries: list, layout_only: bool = False) -> dict:
    doc: dict = {"schema": "project-instance/v0", "parameters": dict(sorted(parameters.items())), "components": [], "instances": {}}
    inst = doc["instances"]
    inst["SysModel"] = sorted(p.name for p in (project / "sysml").glob("*.sysml"))
    inst["SysLib"] = sorted(libraries)
    report_path, att_path = project / CODEGEN_REPORT, project / ATTESTATION_REPORT
    if layout_only or not report_path.is_file():
        return doc  # before the first code generation: the layout only
    entries = dict(json.loads(report_path.read_text())["reports"]["entries"])
    resources = entries["KEY_TOOL_REPORT"]["resources"]
    generated = sorted(r["path"] for r in resources if r["overwrittenIfExists"])
    written_once = sorted(r["path"] for r in resources if not r["overwrittenIfExists"])
    att = {tuple(r["idPath"]): r for r in json.loads(att_path.read_text())["reports"]} if att_path.is_file() else {}

    comps = []
    for _key, v in entries["MicrokitReporterPlugin"]["componentReport"]["entries"]:
        path = v["path"]
        comps.append({"c": path[-1], "id-path": ".".join(path[1:]), "crate": "_".join(path[1:]),
                      "classifier": v["modelImplementation"]["id"], "rust": v["rustReport"]["type"] == "Some",
                      "contract": v["gumboReport"]["type"] == "Some", "_path": tuple(path)})
    comps.sort(key=lambda c: c["id-path"])
    model = {f.name: f.read_text() for f in sorted((project / "sysml").glob("*.sysml"))}

    def defined_in(part_def: str) -> str:
        """The model file that holds `part def <part_def>`: the file a contract is cut from."""
        found = [name for name, text in model.items() if re.search(rf"^\s*part def {re.escape(part_def)}\b", text, re.M)]
        if len(found) != 1:
            sys.exit(f"derive_instance: part definition {part_def} is in {len(found)} model files, expected one")
        return found[0]

    if len({c["c"] for c in comps}) != len(comps):
        sys.exit("derive_instance: two components share a name; the instance file needs unique component ids")
    covered = set()

    def owned(c: dict, rels: list) -> list:
        files = [r.format(crate=c["crate"]) for r in rels]
        present = [f for f in files if f in written_once]
        covered.update(present)
        return present

    contracts, rust, cimpl, tests, scaffold = {}, {}, [], [], []
    for c in comps:
        if owned(c, ["components/{crate}/src/{crate}_user.c"]):
            cimpl.append(c["c"])
        if c["contract"]:
            a = att.get(c["_path"])
            clauses = [f"{r['kind'].lower()}:{r['id']}" for r in a["reports"]] if a else []
            part_def = c["classifier"].split("::")[-1]
            of = defined_in(part_def)
            uses = sorted({Path(s["pos"]["uri"]).name for r in (a["reports"] if a else []) for s in r["slices"]
                           if s["kind"] == "Model" and s["pos"]["uri"].endswith(".sysml")} - {of})
            contracts[c["c"]] = {"of": of, "part_def": part_def, "uses": uses, "clauses": clauses}
        if c["rust"] and owned(c, ["crates/{crate}/src/component/{crate}_app.rs"]):
            app = project / MICROKIT / f"crates/{c['crate']}/src/component/{c['crate']}_app.rs"
            rust[c["c"]] = {"regions": re.findall(r"// BEGIN MARKER (.+)", app.read_text()) if app.is_file() else []}
            if owned(c, ["crates/{crate}/src/test/mod.rs", "crates/{crate}/src/test/tests.rs"]):
                tests.append(c["c"])
            if owned(c, ["crates/{crate}/Cargo.toml", "crates/{crate}/Makefile", "crates/{crate}/rust-toolchain.toml"]):
                scaffold.append(c["c"])
    schedules = sorted(p[: -len(".schedule.xml")] for p in written_once if "/" not in p and p.endswith(".schedule.xml"))
    covered.update(f"{s}.schedule.xml" for s in schedules)
    system = [p for p in generated if p in ("microkit.system", "monitor.microkit.system")]
    data = [p for p in generated if p.startswith("crates/data/src/")]
    doc["components"] = [{k: v for k, v in c.items() if not k.startswith("_")} for c in comps]
    inst.update({"CodegenReport": True, "AttestationReport": att_path.is_file(), "Instance": True,
                 "CompContracts": contracts, "RustImpl": rust,
                 "RustImpl.woven": [c for c, r in rust.items() if r["regions"]],  # the files HAMR weaves regions into
                 "CImpl": cimpl, "CompTests": tests, "Scaffold": scaffold,
                 "Schedule": schedules,
                 "GenCode": {"system": system, "data": data, "rest": [p for p in generated if p not in system and p not in data]}})
    doc["uncovered"] = sorted(p for p in written_once if p not in covered)  # written once, and no kind places them yet
    return doc


class _Dumper(yaml.SafeDumper):
    pass


def _seq(d, data):
    flow = all(isinstance(x, (str, int, bool)) for x in data) and len(data) <= 12 and sum(len(str(x)) for x in data) < 100
    return d.represent_sequence("tag:yaml.org,2002:seq", data, flow_style=flow)


def _map(d, data):
    return d.represent_mapping("tag:yaml.org,2002:map", data, flow_style="c" in data and "crate" in data)


_Dumper.add_representer(list, _seq)
_Dumper.add_representer(dict, _map)


def render(doc: dict) -> str:
    return HEADER + yaml.dump(doc, Dumper=_Dumper, sort_keys=False, width=150)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", required=True, help="the project directory (the `project` root)")
    ap.add_argument("--param", action="append", default=[], metavar="K=V", help="a value command templates need: project, system, system-file")
    ap.add_argument("--library", action="append", default=[], help="a SysLib instance the project's sourcepath names")
    ap.add_argument("-o", "--out", help="where to write the instance file (default: stdout)")
    ap.add_argument("--check", metavar="FILE", help="compare a fresh derivation with FILE; exit 1 if they differ")
    ap.add_argument("--layout-only", action="store_true", help="what is known before any code generation: ignore HAMR's reports")
    args = ap.parse_args()
    doc = derive(Path(args.project), dict(p.split("=", 1) for p in args.param), args.library, args.layout_only)
    if args.check:
        same = yaml.safe_load(Path(args.check).read_text()) == doc
        print(f"{args.check}: {'is' if same else 'is NOT'} what the project's layout and reports give")
        return 0 if same else 1
    text = render(doc)
    if args.out:
        Path(args.out).write_text(text)
        n = doc["instances"]
        print(f"{args.out}: {len(doc['components'])} components, {len(n['SysModel'])} model files, "
              f"{sum(len(v) for v in n.get('GenCode', {}).values())} generated files"
              + (" (the layout only: no code generation yet)" if "GenCode" not in n else ""))
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
