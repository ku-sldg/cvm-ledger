"""
What a project's protocols are (docs/artifact_ontology.md §6): for each chain,
the measurements and runs in order, with their arguments, as the
specification's templates and the project's instance file give them.

One computation with two uses. `write` is the concretizer: it serializes a
plan as a protocol directory, and is not trusted. The conformance tool
(conformance.py) compares a protocol that ran with the plan, step by step.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Dict, List, Optional

from pydantic import BaseModel

from .copland import with_asp_targids
from .spec import FAMILY, Instance, Kind, SpecError, Specification

EXTEND = {"FWD": {"FWD": "EXTEND", "_BODY": 1, "EvInSig": "NONE"}, "ATTRS": []}
REPLACE = {"FWD": {"FWD": "REPLACE", "_BODY": 1}, "ATTRS": []}
SIG_TYPE = {"FWD": {"FWD": "EXTEND", "_BODY": 1, "EvInSig": "ALL"}, "ATTRS": []}
SPEC_ARCHIVE = "specification.json"  # written beside the protocol directories; each meta.json names it


class NothingToMeasure(SpecError):
    """A chain whose targets have no instance in this project yet (before the first code generation)."""


class Step(BaseModel):
    asp: str
    target: str
    args: dict


class Plan(BaseModel):
    chain: str
    steps: List[Step]
    session: dict
    manifest: dict


# ── locations and arguments ──────────────────────────────────────────────────


def resolve(spec: Specification, location: str) -> str:
    """`<root>:<relpath>` under the root bindings the specification carries."""
    root, sep, rel = location.partition(":")
    if not sep or root not in spec.root_names:
        raise SpecError(f"{location!r} is not <root>:<relpath> under a declared root")
    if root not in spec.roots:
        raise SpecError(f"root {root} is not bound")
    return spec.roots[root] if rel in ("", ".") else os.path.join(spec.roots[root], rel)


def substitute(text: str, variables: Dict[str, str]) -> str:
    for k, v in variables.items():
        text = text.replace("{" + k + "}", v)
    if "{" in text and "}" in text:
        raise SpecError(f"{text!r}: a placeholder the instance file gives no value for")
    return text


def token(spec: Specification, tok: str, variables: Dict[str, str]) -> str:
    """One word of a command: placeholders filled, and `root:rel[:root:rel…]` resolved to paths."""
    tok = substitute(tok, variables)
    parts = tok.split(":")
    if len(parts) >= 2 and len(parts) % 2 == 0 and all(p in spec.root_names for p in parts[0::2]):
        return ":".join(resolve(spec, f"{parts[i]}:{parts[i + 1]}") for i in range(0, len(parts), 2))
    return tok


def location_of(spec: Specification, kind: Kind, target: str, name: str):
    if kind.name == "Tool":
        return spec.tool_at.get(name)
    if target in spec.primitives:
        return spec.primitives[target]["at"]
    return kind.at


def measurement_args(spec: Specification, inst: Instance, target: str) -> dict:
    """The arguments of the ASP that measures `target`, from its kind's location
    and the instance file. A view is measured as its parent file, whole; its
    arguments name the parent and what locates the region in it."""
    kind, name = spec.parse(target)
    if kind.view:
        parent = spec.target_id(spec.kinds[kind.view_of], inst.parent_name(kind, name))
        var = inst.variables(kind, name)
        extra = {a: substitute(str(t), var) for a, t in (spec.regions[kind.region].get("args") or {}).items()}
        return {**measurement_args(spec, inst, parent), "view_of": parent, **extra}
    at = location_of(spec, kind, target, name)
    if at is None:
        raise SpecError(f"{target} has no location")
    var = {} if kind.name in ("Tool", "Primitive") else inst.variables(kind, name)
    if kind.content in ("bytes", "digest"):
        if not isinstance(at, str):
            raise SpecError(f"{target}: one file is measured as {kind.content}, and its location is not one")
        return {"filepath": resolve(spec, substitute(at, var)), "env_var": ""}
    if isinstance(at, dict) and "tree" in at:
        return {"root": resolve(spec, substitute(at["tree"], var)), "walk_dirs": ["."], "walk_suffix": at.get("suffix", "")}
    if isinstance(at, dict) and at.get("files") == "from-instance":
        return {"root": resolve(spec, substitute(at["root"], var)), "files": inst.files(kind, name)}
    if isinstance(at, dict) and isinstance(at.get("files"), list):
        roots = {f.partition(":")[0] for f in at["files"]}
        if len(roots) != 1:
            raise SpecError(f"{target}: the files of one set are under one root")
        return {"root": resolve(spec, f"{roots.pop()}:."), "files": [substitute(f.partition(":")[2], var) for f in at["files"]]}
    raise SpecError(f"{target}: location {at!r} is not a file, a tree or a list of files")


# ── which targets, which chains ──────────────────────────────────────────────


def instance_names(spec: Specification, inst: Instance, kind: Kind) -> List[str]:
    if kind.name == "Tool":
        return [t for t, at in spec.tool_at.items() if at]
    if kind.name == "Primitive":
        return [aid.split("/", 1)[1] for aid in spec.primitives]
    return inst.names(kind)


def expand(spec: Specification, inst: Instance, refs: List[str], c: Optional[str] = None) -> List[str]:
    """The target ids a reads/writes/targets list names for this project: a
    kind stands for all its instances. A view whose region no companion
    judges yet is left out."""
    out: List[str] = []
    for ref in refs:
        ref = ref.replace("{c}", c) if c is not None else ref
        if ref in spec.kinds:
            kind = spec.kinds[ref]
            ids = [spec.target_id(kind, n) for n in instance_names(spec, inst, kind)] if spec.measurable(kind) else []
        else:
            ids = [ref] if spec.measurable(spec.parse(ref)[0]) else []
        out += [t for t in ids if t not in out]
    return out


def chains(spec: Specification, inst: Instance) -> List[str]:
    """Every chain this project has a protocol for."""
    out: List[str] = []
    for kind in spec.kinds.values():
        if not kind.view and kind.established == "blessed":
            out += [f"bless/{spec.target_id(kind, n)}" for n in instance_names(spec, inst, kind)]
    out += [f"promote/{c.id}" for c in spec.commands.values() if c.writes and spec.tool_at.get(c.tool) and FAMILY not in c.id]
    for j in spec.judgments.values():
        if j.protocol is None:
            continue
        if j.one_per:
            out += ["judge/" + j.name.replace("{c}", n) for n in inst.names(spec.kinds[j.one_per])]
        else:
            out.append(f"judge/{j.name}")
    return out


# ── the plan of one chain ────────────────────────────────────────────────────


def _measure(spec: Specification, inst: Instance, chain: str, target: str) -> Step:
    kind, _name = spec.parse(target)
    args = measurement_args(spec, inst, target)
    if kind.view:  # read whole, as bytes: recorded by the promote that writes it, else judged on its region
        asp = spec.measure["bytes"]["recording"] if spec.recorded_in(chain, target) else spec.regions[kind.region]["read-as"]
        return Step(asp=asp, target=target, args=args)
    which = "recording" if spec.recorded_in(chain, target) else "asp"
    return Step(asp=spec.measure[kind.content][which], target=target, args=args)


def _run(spec: Specification, inst: Instance, cid: str) -> Step:
    cmd = spec.command(cid)
    if cmd is None or cmd.tool not in spec.run:
        raise SpecError(f"{cid}: no protocol template runs it")
    var = {k: str(v) for k, v in inst.parameters.items()}
    if "/" in cid:  # an instance of a family: the component's values too
        var.update(inst.variables(spec.kinds[cmd.one_per], cid.split("/", 1)[1]))
    return Step(asp=spec.run[cmd.tool]["asp"], target=f"{cid}.result", args={"exe_args": [token(spec, t, var) for t in cmd.run]})


def _judgment(spec: Specification, name: str):
    """(judgment, component or None) for `Name` or an instance `Name/<c>` of a family."""
    if name in spec.judgments:
        return spec.judgments[name], None
    base, sep, c = name.partition("/")
    j = spec.judgments.get(base + FAMILY)
    if not sep or j is None:
        raise SpecError(f"{name} is not a judgment of the specification")
    return j, c


def plan(spec: Specification, inst: Instance, chain: str) -> Plan:
    form, _, rest = chain.partition("/")
    steps: List[Step] = []
    if form == "bless":
        steps = [_measure(spec, inst, chain, rest)]
    elif form == "promote":
        cmd = spec.commands.get(rest)
        if cmd is None or not cmd.writes:
            raise SpecError(f"{chain}: {rest} is not a command that writes")
        parts = {"reads": lambda: [_measure(spec, inst, chain, t) for t in expand(spec, inst, cmd.reads)],
                 "tool": lambda: [_measure(spec, inst, chain, f"Tool/{cmd.tool}")],
                 "commands": lambda: [_run(spec, inst, cmd.id)],
                 "writes": lambda: [_measure(spec, inst, chain, t) for t in expand(spec, inst, cmd.writes)]}
        for part in spec.terms.get("promote", []):
            steps += parts[part]()
    elif form == "judge":
        j, c = _judgment(spec, rest)
        if j.protocol is None:
            raise SpecError(f"{chain}: the judgment has no protocol template yet")
        parts = {"targets": lambda: [_measure(spec, inst, chain, t) for t in expand(spec, inst, j.targets, c)],
                 "commands": lambda: [_run(spec, inst, cid.replace("{c}", c) if c else cid) for cid in j.commands]}
        for part in spec.terms.get("judge", []):
            steps += parts[part]()
    else:
        raise SpecError(f"{chain} is not bless/…, promote/… or judge/…")
    if not steps:
        raise NothingToMeasure(f"{chain}: nothing to measure")
    return Plan(chain=chain, steps=steps, session=session_of(spec, steps), manifest=manifest_of(spec, steps))


def companion_of(spec: Specification, asp: str) -> str:
    for m in spec.measure.values():
        if m["asp"] == asp:
            return m["companion"]
        if m.get("recording") == asp:
            return spec.always_pass
    for r in spec.run.values():
        if r["asp"] == asp:
            return r["companion"]
    for r in spec.regions.values():
        if r["read-as"] == asp:
            return r["companion"]
    raise SpecError(f"no protocol template names a companion for {asp}")


def session_of(spec: Specification, steps: List[Step]) -> dict:
    asps = list(dict.fromkeys(s.asp for s in steps))
    comps = {a: companion_of(spec, a) for a in asps}
    return {"Session_Plc": "P0", "Plc_Mapping": {}, "PubKey_Mapping": {},
            "Session_Context": {"ASP_Types": {**{a: EXTEND for a in asps}, "sig": SIG_TYPE, **{c: REPLACE for c in [*comps.values(), "sig_appr"]}},
                                "ASP_Comps": {**comps, "sig": "sig_appr"}}}


def manifest_of(spec: Specification, steps: List[Step]) -> dict:
    asps = {s.asp for s in steps}
    every = asps | {companion_of(spec, a) for a in asps} | {"sig", "sig_appr"}
    return {"ASPS": sorted(every), "ASP_FS_MAP": {a: spec.binary_of(a) for a in sorted(asps) if spec.binary_of(a) != a}, "POLICY": []}


# ── the concretizer ──────────────────────────────────────────────────────────


def term_of(steps: List[Step]) -> dict:
    """One bseq both_paths chain, nested to the left: bseq runs its branches
    in order, and an EXTEND/InNone ASP must receive empty evidence."""
    nodes = [{"TERM_CONSTRUCTOR": "asp", "TERM_BODY": {"ASP_CONSTRUCTOR": "ASPC", "ASP_BODY": {"ASP_ID": s.asp, "ASP_TARG_ID": s.target}}}
             for s in steps]
    term = nodes[0]
    for n in nodes[1:]:
        term = {"TERM_CONSTRUCTOR": "bseq", "TERM_BODY": ["both_paths", term, n]}
    return term


def directory_of(chain: str) -> str:
    return chain.replace("/", "_")  # a chain id holds slashes; meta.json carries it


def write(p: Plan, out: Path) -> Path:
    """Serialize a plan as a protocol directory under `out`."""
    d = out / directory_of(p.chain)
    d.mkdir(parents=True, exist_ok=True)
    args: Dict[str, dict] = {}
    for s in p.steps:
        args.setdefault(s.asp, {})[s.target] = s.args
    docs = {"term.json": term_of(p.steps), "asp_args.json": {a: with_asp_targids(t) for a, t in args.items()},
            "session.json": p.session, "manifest.json": p.manifest,
            "meta.json": {"id": p.chain, "specification": f"../{SPEC_ARCHIVE}"}}
    for name, doc in docs.items():
        (d / name).write_text(json.dumps(doc, indent=2) + "\n")
    return d


def concretize(spec: Specification, inst: Instance, out: str | Path, only: Optional[List[str]] = None) -> List[str]:
    """Write the protocol directory of every chain of the project (or of
    `only`), and the specification with its root bindings beside them."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / SPEC_ARCHIVE).write_text(spec.archive())
    done = []
    for chain in only or chains(spec, inst):
        try:
            write(plan(spec, inst, chain), out)
        except NothingToMeasure:
            if only:
                raise
            continue  # nothing of its kinds exists yet; it appears once the instance file lists them
        done.append(chain)
    return done
