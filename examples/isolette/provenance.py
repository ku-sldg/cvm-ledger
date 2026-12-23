#!/usr/bin/env python3
"""Print an appraisal's reading and where its goldens came from: provenance.py <appraisal bid>;
or what a reference rests on: provenance.py --blessing <measurement bid>."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cvm_ledger.config import LedgerConfig  # noqa: E402
from cvm_ledger.ledger_immudb import open_ledger  # noqa: E402

ledger = open_ledger(LedgerConfig())
if sys.argv[1] == "--blessing":  # what a reference rests on: provenance.py --blessing <measurement bid>
    b = ledger.blessing_of(sys.argv[2])
    print(f"   {b.protocol_id}: reference {b.bundle_bid[:12]}…, note: {b.note}")
    for abid in b.rests_on:
        v = ledger.get(abid).verdict
        print(f"   rests on appraisal {abid[:12]}…: result {v.result}; protocol {v.protocol}; anchored {v.anchored}")
    sys.exit(0)
rec = ledger.get(sys.argv[1])
v = rec.verdict
print(f"   {rec.protocol_id}: passed {v.passed}; result {v.result}; anchored {v.anchored}; protocol {v.protocol}; stack {v.stack}")
if v.protocol_instance:
    print(f"   protocol checked against the instance file recorded by {v.protocol_instance[:21]}")
for g in rec.golden_provenance:
    print(f"   {g.source:9s} {g.chain or '':44s} {(g.ref or '')[:21]:22s} {len(g.targets)} target(s)")
