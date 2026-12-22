#!/usr/bin/env python3
"""Print an appraisal's reading and where its goldens came from: provenance.py <appraisal bid>."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cvm_ledger.config import LedgerConfig  # noqa: E402
from cvm_ledger.ledger_immudb import open_ledger  # noqa: E402

rec = open_ledger(LedgerConfig()).get(sys.argv[1])
v = rec.verdict
print(f"   {rec.protocol_id}: passed {v.passed}; result {v.result}; anchored {v.anchored}; protocol {v.protocol}; stack {v.stack}")
for g in rec.golden_provenance:
    print(f"   {g.source:9s} {g.chain or '':44s} {(g.ref or '')[:21]:22s} {len(g.targets)} target(s)")
