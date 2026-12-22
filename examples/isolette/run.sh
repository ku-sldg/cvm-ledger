#!/usr/bin/env bash
# The isolette example: cvm-ledger in the HAMR workflow, appraised through
# artifacts.yaml. Usage: run.sh [scenes]   e.g. run.sh 1,2   (default: all).
# The ledger and bids.txt persist between runs; scene 1 starts them afresh.
set -u
EX=$(cd "$(dirname "$0")" && pwd); REPO=$(cd "$EX/../.." && pwd)
L="$REPO/.venv/bin/cvm-ledger"; PY="$REPO/.venv/bin/python"; P="$EX/protocols"
ISL="${ISL:-$HOME/Claude_workspace/INSPECTA-models/isolette}"
export CVM_LEDGER_DIR="${CVM_LEDGER_DIR:-$EX/ledger}" CVM_LEDGER_STATE_DIR="${CVM_LEDGER_STATE_DIR:-$EX/state}"
# run_command_hamr finds `sireum` on PATH: the example's wrapper, so the tool measured is the tool run
export ISOLETTE_SIREUM_HOME="${ISOLETTE_SIREUM_HOME:-$HOME/Applications/Sireum}" CVM_LEDGER_PATH_PREPEND="$EX/bin:$HOME/Claude_workspace/bin"
BIDS="$CVM_LEDGER_STATE_DIR/bids.txt"; SCENES=",${1:-1,2,3,4,5,6,7,8},"; FAIL=0
MWF="$P/judge_ModelWellFormed"; GCA="$P/judge_GenCodeAnchored"; PROMOTE="$P/promote_hamr.codegen"
REGULATE="$P/bless_SysModel_Regulate.sysml"

scene() { printf '\n━━━ Scene %s: %s\n' "$1" "$2"; }
say()   { printf -- '--- %s\n' "$*"; }
on()    { [[ "$SCENES" == *",$1,"* ]]; }
short() { sed -E 's/^[0-9a-f]{64}$/  bundle &/; s/(bundle [0-9a-f]{12})[0-9a-f]*/\1…/'; }
run()   { echo "\$ cvm-ledger ${*//$P\//}" >&2; "$L" "$@"; }
# want <exit> <verb...>: run, show the output with bids shortened, check the exit code; the output stays in $OUT
want()  { local exp=$1; shift; OUT=$(run "$@" 2>&1); local rc=$?; echo "$OUT" | short
          if [ "$rc" -eq "$exp" ]; then echo "   → exit $rc, as expected"; else echo "   → exit $rc, EXPECTED $exp"; FAIL=1; fi; }
remember() { mkdir -p "$(dirname "$BIDS")"; grep -v "^$1=" "$BIDS" 2>/dev/null > "$BIDS.tmp"; echo "$1=$2" >> "$BIDS.tmp"; mv "$BIDS.tmp" "$BIDS"; }
recall()   { grep "^$1=" "$BIDS" | cut -d= -f2; }
bids()     { echo "$OUT" | grep -E '^[0-9a-f]{64}$'; }

if on 1; then
  scene 1 "the administrator blesses the model, the libraries and the tool: one chain each"
  rm -rf "$CVM_LEDGER_DIR" "$CVM_LEDGER_STATE_DIR"
  for d in "$P"/bless_*; do
    bid=$("$L" provision "$d" --note "administrator: initial sanction") || FAIL=1
    printf '  %-46s head %s…\n' "$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1]))["id"])' "$d/meta.json")" "${bid:0:12}"
  done
fi

if on 2; then
  scene 2 "a sanctioned artifact against its own chain: the blessed bytes, a drift, the revert"
  want 0 attest "$REGULATE"
  say "a developer edits Regulate.sysml"
  printf '\n// an unreviewed edit\n' >> "$ISL/sysml/Regulate.sysml"
  want 1 attest "$REGULATE"
  say "reverted"; git -C "$ISL" checkout -- sysml/Regulate.sysml
  want 0 attest "$REGULATE"
fi

if on 3; then
  scene 3 "a judgment reads thirteen chains; nobody has blessed its protocol yet"
  say "ModelWellFormed: HAMR's type checker over the model, the libraries and the jar, each anchored to its own bless/ head"
  want 0 attest "$MWF"
  say "the same run read strictly (CI, a release): the protocol and the stack must be as blessed"
  want 1 attest "$MWF" --strict
  say "the protocol author blesses a measurement of the protocol: its term, session and manifest are now the reference"
  want 0 provision "$MWF" --note "protocol author: reviewed term"
  want 0 attest "$MWF" --strict
fi

if on 4; then
  scene 4 "a model edit: well-formed but unsanctioned; then the administrator re-blesses one file"
  printf '\n// a reviewed change\n' >> "$ISL/sysml/Regulate.sysml"
  say "the developer's run: the type checker passes, the anchoring names the file"
  want 1 attest "$MWF"
  say "the administrator re-blesses Regulate.sysml: its chain's head moves"
  want 0 provision "$REGULATE" --note "administrator: reviewed change"
  say "the judgment follows the new head with no act of its own"
  want 0 attest "$MWF" --strict
  remember mwf_appraisal "$(bids | sed -n 2p)"
fi

if on 5; then
  scene 5 "the promote: HAMR codegen under the CVM, judged on its inputs before it is blessed"
  want 0 measure "$PROMOTE"
  bid=$(bids | head -1); remember promote "$bid"
  say "appraised before blessing: inputs against the current bless/ heads, HAMR's exit live; outputs recorded, not judged"
  want 0 appraise "$bid"
  if echo "$OUT" | grep -Eq '^verdict: (accepted|passed)'; then
    say "accepted, so the administrator blesses it: every generated artifact's golden moves at once"
    want 0 bless "$bid" --note "administrator: promote, inputs anchored, codegen exit 0"
  else
    say "not accepted: the old promote head stays"; FAIL=1
  fi
fi

if on 6; then
  scene 6 "generated code is anchored to the promote head"
  want 0 provision "$GCA" --note "protocol author: reviewed term"
  want 0 attest "$GCA" --strict
  remember gca_appraisal "$(bids | sed -n 2p)"
  f="$ISL/hamr/microkit/types/include/sb_aadl_types.h"; cp "$f" "$f.keep"
  say "a generated header is edited by hand"; printf '\n/* hand edit */\n' >> "$f"
  want 1 attest "$GCA" --strict
  say "restored"; mv "$f.keep" "$f"
  want 0 attest "$GCA" --strict
fi

if on 7; then
  scene 7 "what the ledger holds"
  say "records: $(wc -l < "$CVM_LEDGER_DIR/ledger.jsonl" | tr -d ' ') transactions in $CVM_LEDGER_DIR/ledger.jsonl"
  for which in mwf_appraisal gca_appraisal; do
    say "where the goldens of the $which came from, one entry per chain:"
    "$PY" "$EX/provenance.py" "$(recall $which)"
  done
fi

if on 8; then
  scene 8 "the model edit is withdrawn from the working tree (the ledger keeps its history)"
  git -C "$ISL" checkout -- sysml/Regulate.sysml && echo "   Regulate.sysml restored"
fi

echo; [ $FAIL -eq 0 ] && echo "ALL SCENES AS EXPECTED" || echo "SOME SCENES NOT AS EXPECTED"
exit $FAIL
