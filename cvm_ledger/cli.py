"""The cvm-ledger command line."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from typing import List, Optional

from .appraise import (ACCEPTED_ON, ADVANCES_ON, accepted, appraise, attest, classify, held, in_sync, interpret, publish_appraisal,
                       reading, run_appraisal)
from .bundle_dir import Bundle
from .common import LedgerError
from .config import CvmConfig, LedgerConfig
from .cvm import CvmError, CvmSubprocessClient, ProtocolDir
from .ledger_immudb import open_ledger
from .audit import Audit, RegionCut, audit, clause_text, cut_rule, extract
from .conformance import Conformance, check_bundle as conformance_of, check_directory
from .plan import chains, concretize
from .prov import bless, promote, show
from .runs import fetch_package
from .spec import Instance, Specification
from .runs import publish_measurement, run_measurement
from .summarizer import Component, VerifiedSummarizer, overall
from .sync import Ingest, backup, everything, open_locator, references, sync

EXIT_OK, EXIT_FAILED_VERDICT, EXIT_ERROR = 0, 1, 2


def _client() -> CvmSubprocessClient:
    return CvmSubprocessClient(CvmConfig())


def _summarizer() -> VerifiedSummarizer:
    return VerifiedSummarizer(CvmConfig().evidence_tools)


def readable(reason: str) -> str:
    """A region companion refuses with a JSON object naming regions and clauses; say it in a line."""
    try:
        d = json.loads(reason)
        mismatch = d["mismatch"]
    except (ValueError, TypeError, KeyError):
        return reason
    if mismatch == "no-reference-region":
        return "the reference holds no such region"
    parts = []
    for r in d.get("regions", []):
        if r["status"] != "differs":
            parts.append(f"{r['region']}: {r['status']}")
            continue
        what = [f"{c} {how}" for c, how in r["clauses"].items()] + (["outside any clause"] if r["outside_clause"] else [])
        parts.append(f"{r['region']}: {', '.join(what)}")
    return "regions differ from the reference — " + "; ".join(parts)


def print_verdict(components: List[Component], classes: Optional[List[str]] = None, provenance: Optional[list] = None,
                  strict: bool = False, on: tuple = ACCEPTED_ON, conf: Optional[Conformance] = None) -> int:
    """The reading and every failing component. Under a specification a run
    is `accepted` when its integrity, results and anchoring held, and `passed`
    when every class did and its protocol conforms; the exit code follows the
    first, or the second with `strict`. What does not count is named, not
    itemized."""
    n = len(components)
    if classes is None:
        failing = [c for c in components if not c.passed]
        if components and not failing:
            print(f"verdict: pass ({n} components)")
            return EXIT_OK
        print(f"verdict: FAIL ({len(failing)} of {n} components)")
        for c in failing:
            print(f"  {c.targ_id or c.target_asp}: {c.appr_asp}: {c.reason or 'failed'}")
        return EXIT_FAILED_VERDICT
    r = reading(components, classes, provenance or [])
    protocol = conf.status if conf is not None else "unchecked"
    conforms = protocol == "conforms"
    ok = accepted(components, classes, strict, on, conforms)
    word = "passed" if r["components_held"] and conforms else ("accepted" if ok else "FAIL")
    parts = [f"{n} components", *([f"result {r['result']}"] if r["result"] != "none" else []),
             "anchored" if r["anchored"] else "not anchored", f"protocol {protocol}", f"stack {r['stack']}"]
    print(f"verdict: {word} ({'; '.join(parts)})")
    failing = [(c, k) for c, k in zip(components, classes) if not held(c, k)]
    lines: dict = {}  # a repeated slot (asp:<id> once per dispatch) is one line
    for c, k in failing:
        if strict or k in on:
            reason = readable(c.reason) or ("recorded, not judged" if c.passed else "failed")
            line = f"  [{k}] {c.targ_id or c.target_asp}: {c.appr_asp}: {reason}"
            lines[line] = lines.get(line, 0) + 1
    for line, times in lines.items():
        print(line + (f" (x{times})" if times > 1 else ""))
    for k in dict.fromkeys(k for _c, k in failing if not (strict or k in on)):
        names = list(dict.fromkeys(c.targ_id or c.target_asp for c, kk in failing if kk == k))
        print(f"  (not counted) [{k}] {', '.join(names)}")
    if conf is not None and not conforms:
        for d in conf.differences:
            print(f"  {'' if strict else '(not counted) '}[protocol] {d}")
    return EXIT_OK if ok else EXIT_FAILED_VERDICT


def _conf(rec) -> Optional[Conformance]:
    """The conformance an appraisal record carries, as the tool's result."""
    v = rec.verdict
    return None if v is None or v.protocol is None else Conformance(status=v.protocol, differences=v.protocol_differences,
                                                                    instance_from=v.protocol_instance)


def _publish(bundle: Bundle, ledger, config: LedgerConfig) -> int:
    if bundle.meta.role == "measurement":
        print(publish_measurement(bundle, ledger, config, _summarizer()).bid)
        return EXIT_OK
    rec, components = publish_appraisal(bundle, ledger, config, _summarizer())
    print(rec.bid)
    return print_verdict(components, classify(ledger, rec.inputs[0].bid, components), rec.golden_provenance, conf=_conf(rec))


def cmd_measure(args) -> int:
    bundle = run_measurement(_client(), ProtocolDir.load(args.protocol_dir), _summarizer())
    if args.no_publish:
        print(bundle.write(args.out or tempfile.mkdtemp(prefix="cvm-ledger-")))
        return EXIT_OK
    config = LedgerConfig()
    return _publish(bundle, open_ledger(config), config)


def cmd_publish(args) -> int:
    config = LedgerConfig()
    return _publish(Bundle.load(args.bundle_dir), open_ledger(config), config)


def cmd_bless(args) -> int:
    config = LedgerConfig()
    b = bless(open_ledger(config), config, args.bid, note=args.note or "", supersedes=args.supersedes)
    print(f"blessing/{b.bundle_bid}")
    return EXIT_OK


def cmd_provision(args) -> int:
    if args.no_publish:
        raise LedgerError("provision --no-publish is refused: a blessing needs the bundle in the ledger")
    config = LedgerConfig()
    ledger = open_ledger(config)
    summarizer = _summarizer()
    rec = publish_measurement(run_measurement(_client(), ProtocolDir.load(args.protocol_dir), summarizer), ledger, config, summarizer)
    bless(ledger, config, rec.bid, note=args.note or "")
    print(rec.bid)
    return EXIT_OK


def cmd_promote(args) -> int:
    config = LedgerConfig()
    ledger = open_ledger(config)

    def check() -> Optional[str]:
        if not args.check:
            return None
        done = subprocess.run(args.check, shell=True, capture_output=True, text=True)
        return None if done.returncode == 0 else f"the release's check refused the run: {(done.stdout or done.stderr).strip()[:200]}"

    measurement, appraisal, components, blessing, why = promote(_client(), ledger, config, _summarizer(),
                                                                ProtocolDir.load(args.protocol_dir), note=args.note or "", check=check)
    print(measurement.bid)
    print(appraisal.bid)
    v = appraisal.verdict
    print_verdict(components, classify(ledger, measurement.bid, components), appraisal.golden_provenance, on=ADVANCES_ON, conf=_conf(appraisal))
    if blessing is None:
        print(f"reference of {measurement.protocol_id} not advanced: {why}")
        return EXIT_FAILED_VERDICT
    print(f"reference of {measurement.protocol_id} advanced: blessing/{blessing.bundle_bid}")
    return EXIT_OK


def _roots(args) -> dict:
    """Root bindings: the stack's from the CVM configuration, then --root name=path."""
    cvm = CvmConfig()
    roots = {"cvm": cvm.cvm_binary, "asp_bin": cvm.asp_bin, "evidence_tools": cvm.evidence_tools}
    for r in args.root or []:
        name, sep, path = r.partition("=")
        if not sep:
            raise LedgerError(f"--root {r}: write <name>=<path>")
        roots[name] = path
    return roots


def cmd_concretize(args) -> int:
    spec = Specification.load(args.spec, _roots(args))
    done = concretize(spec, Instance.load(args.instance), args.out, args.chain or None)
    print(f"{args.out}: {len(done)} protocols")
    for form in ("bless", "promote", "judge"):
        ids = [c for c in done if c.startswith(form + "/")]
        print(f"  {form}: {len(ids)}" + (f" ({', '.join(ids)})" if len(ids) <= 4 else ""))
    return EXIT_OK


def cmd_conforms(args) -> int:
    """A stored measurement against its template and the recorded instance file, or a protocol directory against a given one."""
    if args.instance:
        protocol = ProtocolDir.load(args.what)
        if protocol.specification is None:
            raise LedgerError(f"{args.what} names no specification")
        diffs = check_directory(Specification.from_archive(protocol.specification), Instance.load(args.instance), protocol)
        conf = Conformance(status="conforms" if not diffs else "differs", differences=diffs)
    else:
        ledger = open_ledger(LedgerConfig())
        conf = conformance_of(ledger, ledger.get(args.what))
        if conf is None:
            raise LedgerError(f"{args.what} was measured without a specification")
    print(f"protocol {conf.status}" + (f" (instance file of {conf.instance_from})" if conf.instance_from else ""))
    for d in conf.differences:
        print(f"  {d}")
    return EXIT_OK if conf.status == "conforms" else EXIT_FAILED_VERDICT


def _cutter() -> RegionCut:
    return RegionCut(os.path.join(CvmConfig().asp_bin, "region_cut"))


def print_audit(a: Audit) -> None:
    r = a.reading
    print(f"audit of {a.appraisal[:19]}… judging {a.judged[:19]}… ({a.chain})")
    print(f"  recorded reading: {'passed' if r['passed'] else 'not passed'}; result {r['result']}; "
          f"{'anchored' if r['anchored'] else 'not anchored'}; protocol {r['protocol']}; stack {r['stack']}")
    for t in a.targets:
        print(f"\n{t.target}: {t.verdict}" + ("" if t.consistent else "   ** INCONSISTENT with the record **"))
        if t.judged:
            print(f"  judged      {t.judged.bundle[:19]}… slot {t.judged.slot}  sha256 {t.judged.sha256[:12]}… ({t.judged.size} bytes)")
        ref = t.reference
        if ref:
            print(f"  reference   {ref.bundle[:19]}… slot {ref.slot}  sha256 {ref.sha256[:12]}… ({ref.size} bytes)")
            print(f"              the reference of {ref.chain}" + (f", blessed {ref.blessed_at} by key {ref.blessed_by[:19] or '(none)'}" if ref.source == "blessing" else ", named by --against")
                  + (f': "{ref.note}"' if ref.note else ""))
            for bid in ref.rests_on:
                print(f"              which rests on appraisal bundle/{bid[:12]}…")
            print(f"              the appraisal's signed request carries this golden: {'yes' if ref.in_request else 'NO'}")
        if t.region:
            g = t.region
            where = ", ".join(f"{k} {v}" for k, v in g.arguments.items())
            print(f"  region      {g.rule}" + (f" ({where})" if where else "") + f" of {g.of}")
            if not g.reference_has_region:
                print("              the reference holds no such region")
            differing = {c: how for c, how in g.clauses.items() if how != "equal"}
            off = {n: how for n, how in g.regions.items() if how not in ("equal", "differs")}
            print(f"              {len(g.clauses) - len(differing)} of {len(g.clauses)} clauses equal" + (f" in {len(g.regions)} regions" if len(g.regions) > 1 else ""))
            for c, how in differing.items():
                print(f"              {c}: {how}")
            for n, how in off.items():
                print(f"              region {n}: {how}")
            for n in g.outside_clause:
                print(f"              region {n}: differs outside any clause")
        elif t.equal is not None:
            print(f"  bytes       {'equal' if t.equal else 'different'}")
            for path, how in list(t.paths.items())[:10]:
                print(f"              {path}: {how}")
        for tr in t.translated:
            if not tr.read_by_promote:
                print(f"  translated  the reference run of {tr.chain} ({tr.promote[:21]}…) did not read {t.region.of}")
            else:
                print(f"  translated  the reference run of {tr.chain} ({tr.promote[:21]}…) read "
                      + ("this same region" if tr.same else "a DIFFERENT version of this region: " + ", ".join(f"{c} {how}" for c, how in tr.clauses.items())))
        for n in t.notes:
            print(f"  note        {n}")
        if t.reason and not t.region and not t.paths:
            print(f"  reason      {readable(t.reason)}")
    print(f"\n{'the evidence holds for every audited target' if a.holds else 'the evidence does NOT hold for every audited target'}")


def cmd_audit(args) -> int:
    ledger = open_ledger(LedgerConfig())
    cutter = _cutter()
    a = audit(ledger, args.bid, cutter, args.target or None)
    if args.json:
        print(json.dumps(a.model_dump(mode="json"), indent=1))
        return EXIT_OK if a.holds else EXIT_FAILED_VERDICT
    print_audit(a)
    if args.clause:  # the clause itself, as each stored copy has it
        from .appraise import measured_args, specification_of
        judged_rec, payload, _s = fetch_package(ledger, a.judged.split("/", 1)[1])
        spec, measured = specification_of(ledger, judged_rec), measured_args(payload[1])
        for t in a.targets:
            if t.region is None or args.clause not in t.region.clauses or not t.reference:
                continue
            rule = cut_rule(spec, t.target, measured.get(t.target) or {})
            for label, side in (("judged", t.judged), ("reference", t.reference)):
                lines = clause_text(ledger, cutter, side, rule, args.clause)
                print(f"\n--- {t.target}: {args.clause}, as {label} ({side.bundle[:19]}…)")
                print("\n".join(lines) if lines is not None else "(this copy has no such clause)")
    if args.out:  # both copies of each audited target, as files
        os.makedirs(args.out, exist_ok=True)
        for t in a.targets:
            for label, side in (("judged", t.judged), ("reference", t.reference)):
                if side is not None:
                    path = os.path.join(args.out, f"{t.target.replace('/', '_')}.{label}")
                    with open(path, "wb") as f:
                        f.write(extract(ledger, side))
                    print(f"wrote {path}")
    return EXIT_OK if a.holds else EXIT_FAILED_VERDICT


def cmd_in_sync(args) -> int:
    rows = in_sync(open_ledger(LedgerConfig()), args.chain)
    stale = [r for r in rows if not r[3]]
    print(f"{args.chain}: {'in sync' if not stale else 'NOT in sync'} ({len(rows) - len(stale)} of {len(rows)} inputs are the blessed ones)")
    for target, chain, head, _eq in stale:
        print(f"  {target}: " + (f"differs from the head of {chain} ({head[:12]}…)" if head else f"{chain} has no head"))
    return EXIT_OK if not stale else EXIT_FAILED_VERDICT


def cmd_appraise(args) -> int:
    config = LedgerConfig()
    ledger = open_ledger(config)
    if args.no_publish:
        bundle = run_appraisal(_client(), ledger, args.bid, _summarizer(), args.against)
        components = interpret(bundle, _summarizer())
        print(bundle.write(args.out or tempfile.mkdtemp(prefix="cvm-ledger-")))
        return print_verdict(components, classify(ledger, args.bid, components), bundle.meta.against, args.strict,
                             conf=conformance_of(ledger, ledger.get(args.bid)))
    rec, components = appraise(_client(), ledger, config, _summarizer(), args.bid, args.against)
    print(rec.bid)
    return print_verdict(components, classify(ledger, args.bid, components), rec.golden_provenance, args.strict, conf=_conf(rec))


def cmd_attest(args) -> int:
    config = LedgerConfig()
    ledger = open_ledger(config)
    measurement, appraisal, components = attest(_client(), ledger, config, _summarizer(),
                                                ProtocolDir.load(args.protocol_dir), args.against)
    print(measurement.bid)
    print(appraisal.bid)
    return print_verdict(components, classify(ledger, measurement.bid, components), appraisal.golden_provenance, args.strict,
                         conf=_conf(appraisal))


def _report(report, verb: str = "") -> int:
    for line in report.lines(verb):
        print(line)
    return EXIT_OK if report.ok else EXIT_ERROR


def _ingest(config: LedgerConfig) -> Ingest:
    return Ingest(_client(), _summarizer(), config)


def _backed_up(ledger, config, args) -> None:
    """The convention: this host's ledger is replayed to its backup before a merge writes anywhere."""
    if getattr(args, "no_backup", False):
        return
    for line in backup(ledger, config).lines("backup"):
        print(line)


def cmd_backup(args) -> int:
    config = LedgerConfig()
    return _report(backup(open_ledger(config), config), "backup")


def cmd_push(args) -> int:
    config = LedgerConfig()
    mine = open_ledger(config)
    _backed_up(mine, config, args)
    return _report(sync(mine, open_locator(args.ledger, config), ingest=_ingest(config)))


def cmd_pull(args) -> int:
    config = LedgerConfig()
    mine = open_ledger(config)
    _backed_up(mine, config, args)
    source = open_locator(args.ledger, config)
    include = references(source, args.protocol) if args.protocol else everything
    return _report(sync(source, mine, include, ingest=_ingest(config)))


def cmd_show(args) -> int:
    print(json.dumps(show(open_ledger(LedgerConfig()), args.bid), indent=1))
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cvm-ledger", description=__doc__)
    sub = p.add_subparsers(dest="verb", required=True)

    def no_publish(sp, what: str) -> None:
        sp.add_argument("--no-publish", action="store_true", help=f"write {what} instead of publishing")
        sp.add_argument("-o", "--out", metavar="BUNDLE_DIR", help="where --no-publish writes (default: a temp dir)")

    def judging(sp) -> None:
        sp.add_argument("--against", metavar="[CHAIN=]REF", action="append",
                        help="a measurement bid or blessing/<bid> in place of a chain's head; bare, the protocol's own chain; "
                             "<chain>=<ref> for another (repeatable; under a specification)")
        sp.add_argument("--strict", action="store_true",
                        help="under a specification: exit 0 only when every class held and the protocol conforms")

    m = sub.add_parser("measure", help="run a protocol dir's term and publish the bundle")
    m.add_argument("protocol_dir")
    no_publish(m, "a bundle dir")
    m.set_defaults(fn=cmd_measure)

    pb = sub.add_parser("publish", help="publish a bundle dir measured or appraised elsewhere")
    pb.add_argument("bundle_dir")
    pb.set_defaults(fn=cmd_publish)

    b = sub.add_parser("bless", help="mark a measurement bundle as the reference for its protocol")
    b.add_argument("bid")
    b.add_argument("--note")
    b.add_argument("--supersedes", nargs="*", metavar="BID",
                   help="the blessings this one replaces (default: the chain head; required on a fork)")
    b.set_defaults(fn=cmd_bless)

    pv = sub.add_parser("provision", help="measure then bless")
    pv.add_argument("protocol_dir")
    pv.add_argument("--note")
    pv.add_argument("--no-publish", action="store_true", help=argparse.SUPPRESS)
    pv.set_defaults(fn=cmd_provision)

    pm = sub.add_parser("promote", help="run a command that writes, and advance its reference if and only if it exited cleanly")
    pm.add_argument("protocol_dir")
    pm.add_argument("--note")
    pm.add_argument("--check", metavar="COMMAND", help="the release's own test of the run, before the reference moves: a shell command; "
                                                       "non-zero keeps the old reference (e.g. the instance file is what this run's reports give)")
    pm.set_defaults(fn=cmd_promote)

    cz = sub.add_parser("concretize", help="write a project's protocol directories from a specification and an instance file")
    cz.add_argument("--spec", required=True, help="the specification directory")
    cz.add_argument("--instance", required=True, help="the project's instance file")
    cz.add_argument("--root", action="append", metavar="NAME=PATH", help="bind a root of the specification (repeatable)")
    cz.add_argument("--chain", action="append", help="only this chain (repeatable; default: every chain of the project)")
    cz.add_argument("-o", "--out", required=True, help="where the protocol directories go")
    cz.set_defaults(fn=cmd_concretize)

    cf = sub.add_parser("conforms", help="check a stored measurement, or a protocol directory, against its template")
    cf.add_argument("what", help="a measurement bid, or with --instance a protocol directory")
    cf.add_argument("--instance", help="the instance file to check a protocol directory against")
    cf.set_defaults(fn=cmd_conforms)

    au = sub.add_parser("audit", help="for an appraisal: each target's judged bytes, its reference and the blessing behind it; "
                                      "for a view, each clause on both sides. Reads the ledger only")
    au.add_argument("bid", help="an appraisal bid")
    au.add_argument("--target", action="append", help="only this target (repeatable; default: every judged target)")
    au.add_argument("--clause", help="also print this clause as each stored copy has it, e.g. 'case REQ_1'")
    au.add_argument("--out", metavar="DIR", help="also write both copies of each audited target to DIR")
    au.add_argument("--json", action="store_true", help="the audit as JSON")
    au.set_defaults(fn=cmd_audit)

    ins = sub.add_parser("in-sync", help="compare what a promote's reference run read with the currently blessed inputs (no CVM run)")
    ins.add_argument("chain", help="promote/<tool>.<command>")
    ins.set_defaults(fn=cmd_in_sync)

    ap = sub.add_parser("appraise", help="judge a stored measurement against the reference")
    ap.add_argument("bid")
    judging(ap)
    no_publish(ap, "the appraisal bundle dir")
    ap.set_defaults(fn=cmd_appraise)

    at = sub.add_parser("attest", help="measure, publish, then appraise")
    at.add_argument("protocol_dir")
    judging(at)
    at.set_defaults(fn=cmd_attest)

    loc = "a directory, immudb://user@host:port/db, or git:<clone path>"
    nb = dict(action="store_true", help="skip the backup of this ledger that otherwise precedes the merge")
    pu = sub.add_parser("push", help="back up this ledger, then replay it into another, blobs included")
    pu.add_argument("ledger", help=loc)
    pu.add_argument("--no-backup", **nb)
    pu.set_defaults(fn=cmd_push)

    pl = sub.add_parser("pull", help="back up this ledger, then replay another into it: the named protocols' references, or everything")
    pl.add_argument("ledger", help=loc)
    pl.add_argument("--protocol", nargs="*", metavar="ID", help="take only these protocols' blessing chains and bundles")
    pl.add_argument("--no-backup", **nb)
    pl.set_defaults(fn=cmd_pull)

    bk = sub.add_parser("backup", help="replay this ledger into CVM_LEDGER_BACKUP and check every record arrived")
    bk.set_defaults(fn=cmd_backup)

    s = sub.add_parser("show", help="print a bundle's record, verdict and provenance view")
    s.add_argument("bid")
    s.set_defaults(fn=cmd_show)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except (LedgerError, CvmError, FileNotFoundError, ValueError) as e:
        print(f"cvm-ledger {args.verb}: {e}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
