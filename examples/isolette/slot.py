#!/usr/bin/env python3
"""Print one slot of a stored measurement bundle: slot.py <bid> <target id>.
With --exit, read it as a run_command result: summarize, exit with its exit_code."""
import base64
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cvm_ledger.appraise import goldens_of  # noqa: E402
from cvm_ledger.config import LedgerConfig  # noqa: E402
from cvm_ledger.ledger_immudb import open_ledger  # noqa: E402

ledger = open_ledger(LedgerConfig())
slots = goldens_of(ledger, ledger.get(sys.argv[1]))
raw = base64.b64decode(slots[sys.argv[2]]).decode(errors="replace")
if "--exit" in sys.argv:
    r = json.loads(raw)
    print(f"   exit_code {r['exit_code']}; stdout {len(r['stdout'])} bytes; stderr {len(r['stderr'])} bytes")
    sys.exit(r["exit_code"])
sys.stdout.write(raw)
