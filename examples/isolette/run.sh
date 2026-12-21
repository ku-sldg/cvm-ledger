#!/usr/bin/env bash
# The isolette example: cvm-ledger in the HAMR workflow, in scenes.
# Usage: run.sh [scenes]   e.g. run.sh 1,2   (default: all). See README.md.
set -u
EX=$(cd "$(dirname "$0")" && pwd); REPO=$(cd "$EX/../.." && pwd)
L="$REPO/.venv/bin/cvm-ledger"; PY="$REPO/.venv/bin/python"; P="$EX/protocols"
ISL="${ISL:-$HOME/Claude_workspace/INSPECTA-models/isolette}"
export CVM_LEDGER_DIR="${CVM_LEDGER_DIR:-$EX/ledger}" CVM_LEDGER_STATE_DIR="${CVM_LEDGER_STATE_DIR:-$EX/state}"
# run_command_hamr finds `sireum` on PATH: the example's wrapper, so the tool measured is the tool run
export ISOLETTE_SIREUM_HOME="${ISOLETTE_SIREUM_HOME:-$HOME/Applications/Sireum}" CVM_LEDGER_PATH_PREPEND="$EX/bin:$HOME/Claude_workspace/bin"
BIDS="$CVM_LEDGER_STATE_DIR/bids.txt"; SCENES=",${1:-1,2,3,4,5,6},"; FAIL=0

scene() { printf '\n━━━ Scene %s: %s\n' "$1" "$2"; }
on()    { [[ "$SCENES" == *",$1,"* ]]; }
run()   { echo "\$ cvm-ledger $*" >&2; "$L" "$@"; }
want()  { local exp=$1; shift; "$@"; local rc=$?
          if [ "$rc" -eq "$exp" ]; then echo "   → exit $rc, as expected"; else echo "   → exit $rc, EXPECTED $exp"; FAIL=1; fi; }
remember() { mkdir -p "$(dirname "$BIDS")"; grep -v "^$1=" "$BIDS" 2>/dev/null > "$BIDS.tmp"; echo "$1=$2" >> "$BIDS.tmp"; mv "$BIDS.tmp" "$BIDS"; }
recall()   { grep "^$1=" "$BIDS" | cut -d= -f2; }

if on 1; then
  scene 1 "the administrator blesses the model files and the tool identities (stage 1)"
  rm -rf "$CVM_LEDGER_DIR" "$CVM_LEDGER_STATE_DIR"
  for d in tools_HamrVersion tools_SysmlLibs "$P"/model_*; do
    id=$(basename "$d"); bid=$(run provision "$P/$id" --note "stage 1 bless") || FAIL=1
    echo "$bid"; remember "$id" "$bid"
  done
fi

if on 2; then
  scene 2 "attest a model file: the blessed bytes, a drift, the revert (stage 1)"
  want 0 run attest "$P/model_Regulate"
  echo "--- a developer edits Regulate.sysml"
  printf '\n// an unreviewed edit\n' >> "$ISL/sysml/Regulate.sysml"
  want 1 run attest "$P/model_Regulate"
  echo "--- reverted"; git -C "$ISL" checkout -- sysml/Regulate.sysml
  want 0 run attest "$P/model_Regulate"
fi

if on 3; then
  scene 3 "the promote: measure codegen (HAMR runs in place), bless only if HAMR exited cleanly (stage 2)"
  before=$(git -C "$ISL" status --short | wc -l | tr -d ' ')
  bid=$(run measure "$P/codegen") || FAIL=1; echo "$bid"; remember codegen "$bid"
  echo "--- HAMR's own slot (target codegen):"
  "$PY" "$EX/slot.py" "$bid" codegen --exit
  if [ $? -eq 0 ]; then run bless "$bid" --note "promote: codegen exited 0" || FAIL=1
  else echo "   HAMR failed: the old codegen head stays"; FAIL=1; fi
  after=$(git -C "$ISL" status --short | wc -l | tr -d ' ')
  echo "--- files codegen rewrote in INSPECTA-models/isolette (git status entries): $before before, $after after"
fi

if on 4; then
  scene 4 "anchoring between promotes: gencode judged, a generated file drifts, it is restored (stage 2)"
  bid=$(run provision "$P/gencode" --note "pin the gencode configuration") || FAIL=1; echo "$bid"
  out=$(run attest "$P/gencode"); rc=$?; echo "$out"; remember gencode_appraisal "$(echo "$out" | sed -n 2p)"
  [ $rc -eq 0 ] && echo "   → exit 0, as expected" || { echo "   → exit $rc, EXPECTED 0"; FAIL=1; }
  f="$ISL/hamr/microkit/types/include/sb_aadl_types.h"; cp "$f" "$f.keep"
  echo "--- a generated header is edited by hand"; printf '\n/* hand edit */\n' >> "$f"
  want 1 run attest "$P/gencode"
  echo "--- regenerated (restored)"; mv "$f.keep" "$f"
  want 0 run attest "$P/gencode"
fi

if on 5; then
  scene 5 "a judgment: tipe, ModelWellFormed, the exit code is the verdict (stage 4)"
  bid=$(run provision "$P/tipe" --note "pin the tipe configuration") || FAIL=1; echo "$bid"
  want 0 run attest "$P/tipe"
fi

if on 6; then
  scene 6 "what the ledger holds"
  echo "--- records: $(wc -l < "$CVM_LEDGER_DIR/ledger.jsonl") in $CVM_LEDGER_DIR/ledger.jsonl"
  echo "--- the codegen head's provenance view:"
  run show "$(recall codegen)" | "$PY" -c 'import json,sys; d=json.load(sys.stdin); print(json.dumps({k:v for k,v in d.items() if k!="record"}, indent=1)[:3000])'
  echo "--- the gencode appraisal: its verdict and where its goldens came from:"
  run show "$(recall gencode_appraisal)" | "$PY" -c 'import json,sys; r=json.load(sys.stdin)["record"]; print(json.dumps({k: r[k] for k in ("protocol_id","inputs","verdict","golden_provenance")}, indent=1))'
fi

echo; [ $FAIL -eq 0 ] && echo "ALL SCENES AS EXPECTED" || echo "SOME SCENES NOT AS EXPECTED"
exit $FAIL
