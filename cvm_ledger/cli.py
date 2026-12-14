"""The cvm-ledger command line."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from typing import List, Optional

from .bundle_dir import Bundle
from .common import LedgerError
from .config import CvmConfig, LedgerConfig
from .cvm import CvmError, CvmSubprocessClient, ProtocolDir
from .ledger_immudb import open_ledger
from .prov import bless, show
from .runs import publish_measurement, run_measurement

EXIT_OK, EXIT_REFUSED, EXIT_FAILED = 0, 1, 2


def _publish_bundle(bundle: Bundle, ledger, config: LedgerConfig) -> str:
    if bundle.meta.role != "measurement":
        raise LedgerError("publishing an appraisal bundle directory is not supported yet")
    rec = publish_measurement(bundle, ledger, config)
    return rec.bid


def cmd_measure(args) -> int:
    protocol = ProtocolDir.load(args.protocol_dir)
    bundle = run_measurement(CvmSubprocessClient(CvmConfig()), protocol)
    if args.no_publish:
        out = args.out or tempfile.mkdtemp(prefix="cvm-ledger-")
        print(bundle.write(out))
        return EXIT_OK
    print(_publish_bundle(bundle, open_ledger(LedgerConfig()), LedgerConfig()))
    return EXIT_OK


def cmd_publish(args) -> int:
    bundle = Bundle.load(args.bundle_dir)
    print(_publish_bundle(bundle, open_ledger(LedgerConfig()), LedgerConfig()))
    return EXIT_OK


def cmd_bless(args) -> int:
    config = LedgerConfig()
    b = bless(open_ledger(config), config, args.bid, note=args.note or "")
    print(f"blessing/{b.bundle_bid}")
    return EXIT_OK


def cmd_provision(args) -> int:
    if args.no_publish:
        raise LedgerError("provision --no-publish is refused: a blessing needs the bundle in the ledger")
    config = LedgerConfig()
    ledger = open_ledger(config)
    bundle = run_measurement(CvmSubprocessClient(CvmConfig()), ProtocolDir.load(args.protocol_dir))
    bid = _publish_bundle(bundle, ledger, config)
    bless(ledger, config, bid, note=args.note or "")
    print(bid)
    return EXIT_OK


def cmd_show(args) -> int:
    print(json.dumps(show(open_ledger(LedgerConfig()), args.bid), indent=1))
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cvm-ledger", description=__doc__)
    sub = p.add_subparsers(dest="verb", required=True)

    m = sub.add_parser("measure", help="run a protocol dir's term and publish the bundle")
    m.add_argument("protocol_dir")
    m.add_argument("--no-publish", action="store_true", help="write a bundle dir instead of publishing")
    m.add_argument("-o", "--out", metavar="BUNDLE_DIR", help="where --no-publish writes (default: a temp dir)")
    m.set_defaults(fn=cmd_measure)

    pb = sub.add_parser("publish", help="publish a bundle dir measured elsewhere")
    pb.add_argument("bundle_dir")
    pb.set_defaults(fn=cmd_publish)

    b = sub.add_parser("bless", help="mark a measurement bundle as the reference for its protocol")
    b.add_argument("bid")
    b.add_argument("--note")
    b.set_defaults(fn=cmd_bless)

    pv = sub.add_parser("provision", help="measure then bless")
    pv.add_argument("protocol_dir")
    pv.add_argument("--note")
    pv.add_argument("--no-publish", action="store_true", help=argparse.SUPPRESS)
    pv.set_defaults(fn=cmd_provision)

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
        return EXIT_FAILED


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
