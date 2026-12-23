#!/usr/bin/env bash
# The isolette example: cvm-ledger in the HAMR workflow, driven by the
# specification of a HAMR release (../hamr/) and this project's instance file.
# Usage: run.sh [scenes]   e.g. run.sh 1,2   (default: all, from an empty ledger).
set -u
EX=$(cd "$(dirname "$0")" && pwd); REPO=$(cd "$EX/../.." && pwd); SPEC="$REPO/examples/hamr"
L="$REPO/.venv/bin/cvm-ledger"; PY="$REPO/.venv/bin/python"; P="$EX/protocols"; INSTANCE="$EX/instance.yaml"
ISL="${ISL:-$HOME/Claude_workspace/INSPECTA-models/isolette}"
SYSML_LIBS="${SYSML_LIBS:-$HOME/Claude_workspace/sysml-aadl-libraries}"
export CVM_LEDGER_DIR="${CVM_LEDGER_DIR:-$EX/ledger}" CVM_LEDGER_STATE_DIR="${CVM_LEDGER_STATE_DIR:-$EX/state}"
# run_command_hamr finds `sireum` on PATH: the example's wrapper, so the tool measured is the tool run
export ISOLETTE_SIREUM_HOME="${ISOLETTE_SIREUM_HOME:-$HOME/Applications/Sireum}" CVM_LEDGER_PATH_PREPEND="$EX/bin:$HOME/Claude_workspace/bin"
BIDS="$CVM_LEDGER_STATE_DIR/bids.txt"; SCENES=",${1:-1,2,3,4,5,6,7,8,9,10},"; FAIL=0
MWF="$P/judge_ModelWellFormed"; GCA="$P/judge_GenCodeAnchored"; PROMOTE="$P/promote_hamr.codegen"
REGULATE="$P/bless_SysModel_Regulate.sysml"; MONITOR="$P/bless_SysModel_Monitor.sysml"
ALIGNED="$P/judge_GumboVerusConsistent_ma"   # the alignment judgment of one component: the Manage Alarm thread
APP="$ISL/hamr/microkit/crates/thermostat_mt_ma_ma/src/component/thermostat_mt_ma_ma_app.rs"
tweak() { "$PY" "$EX/tweak.py" "$@" || { echo "   tweak failed: $*"; FAIL=1; }; }

scene() { printf '\n━━━ Scene %s: %s\n' "$1" "$2"; }
say()   { printf -- '--- %s\n' "$*"; }
on()    { [[ "$SCENES" == *",$1,"* ]]; }
short() { sed -E 's/^[0-9a-f]{64}$/  bundle &/; s/(bundle [0-9a-f]{12})[0-9a-f]*/\1…/'; }
run()   { echo "\$ cvm-ledger ${*//$P\//}" | sed -E "s|--check .*|--check '<derive --check>'|" >&2; "$L" "$@"; }
# want <exit> <verb...>: run, show the output with bids shortened, check the exit code; the output stays in $OUT
want()  { local exp=$1; shift; OUT=$(run "$@" 2>&1); local rc=$?; echo "$OUT" | short
          if [ "$rc" -eq "$exp" ]; then echo "   → exit $rc, as expected"; else echo "   → exit $rc, EXPECTED $exp"; FAIL=1; fi; }
remember() { mkdir -p "$(dirname "$BIDS")"; grep -v "^$1=" "$BIDS" 2>/dev/null > "$BIDS.tmp"; echo "$1=$2" >> "$BIDS.tmp"; mv "$BIDS.tmp" "$BIDS"; }
recall()   { grep "^$1=" "$BIDS" | cut -d= -f2; }
bids()     { echo "$OUT" | grep -E '^[0-9a-f]{64}$'; }

# the three tools: derive the instance file, concretize the templates with it, and (inside cvm-ledger) check conformance
DERIVE=("$PY" "$SPEC/tools/derive_instance.py" --project "$ISL" --library hamr-aadl
        --param project=isolette --param "system=Isolette::Isolette_Single_Sensor" --param system-file=Isolette.sysml)
derive()     { "${DERIVE[@]}" "$@" | sed 's/^/   /'; }
concretize() { rm -rf "$P"; "$L" concretize --spec "$SPEC" --instance "$INSTANCE" -o "$P" \
                 --root "project=$ISL" --root "hamr=$ISOLETTE_SIREUM_HOME" --root "sysml_libs=$SYSML_LIBS" --root "assurance=$EX" | sed 's/^/   /'; }
CHECK="$(printf '%q ' "${DERIVE[@]}") --check $(printf '%q' "$INSTANCE")"   # is the instance file what this run's reports give?

if on 1; then
  scene 1 "set up: what is known before any code generation, and the administrator's blessings"
  rm -rf "$CVM_LEDGER_DIR" "$CVM_LEDGER_STATE_DIR"
  say "the instance file, from the project's layout alone; the templates filled in from it"
  derive --layout-only -o "$INSTANCE"; concretize
  say "the administrator blesses the model, the libraries, the tool, and the stack's binaries: one chain each"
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
  scene 3 "a judgment reads thirteen chains; no instance of its protocol is blessed"
  say "ModelWellFormed: HAMR's type checker over the model, the libraries and the jar, each anchored to its own bless/ head"
  want 0 attest "$MWF"
  say "read strictly, it does not pass yet: no code-generation run has recorded an instance file to check its arguments against"
  want 1 attest "$MWF" --strict
fi

if on 4; then
  scene 4 "a model edit, and code generation that does not wait for it to be blessed"
  printf '\n// a reviewed change\n' >> "$ISL/sysml/Regulate.sysml"
  say "the developer's run: the type checker passes, the anchoring names the file"
  want 1 attest "$MWF"
  say "the first promote of a project: its protocol lists no generated file, so the run cannot conform"
  want 1 promote "$PROMOTE" --check "$CHECK"
  say "the instance file derived again, now from that run's reports; the templates filled in again"
  derive -o "$INSTANCE"; concretize
  say "a run in which HAMR fails never becomes the reference: a syntax error, for one run"
  printf 'part def {\n' >> "$ISL/sysml/Regulate.sysml"
  want 1 promote "$PROMOTE" --check "$CHECK"
  sed -i '' -e '$ d' "$ISL/sysml/Regulate.sysml"
  say "the same code generation, recorded in full: a clean exit and a conforming run are the conditions"
  want 0 promote "$PROMOTE" --check "$CHECK"
  remember promote "$(bids | head -1)"
  say "sanctioned is a comparison made afterwards: this run read a Regulate.sysml nobody has blessed"
  want 1 in-sync promote/hamr.codegen
fi

if on 5; then
  scene 5 "the administrator blesses the model after the fact; no second code generation"
  want 0 provision "$REGULATE" --note "administrator: reviewed change"
  say "the reference run read exactly these bytes, so it is in sync as it stands"
  want 0 in-sync promote/hamr.codegen
  say "and the judgment passes strictly, with no blessing of its own: anchored, conforming, the stack as blessed"
  want 0 attest "$MWF" --strict
  remember mwf_measurement "$(bids | sed -n 1p)"; remember mwf_appraisal "$(bids | sed -n 2p)"
fi

if on 6; then
  scene 6 "generated code is anchored to the promote's reference"
  want 0 attest "$GCA" --strict
  remember gca_appraisal "$(bids | sed -n 2p)"
  f="$ISL/hamr/microkit/types/include/sb_aadl_types.h"; cp "$f" "$f.keep"
  say "a generated header is edited by hand"; printf '\n/* hand edit */\n' >> "$f"
  want 1 attest "$GCA" --strict
  say "restored"; mv "$f.keep" "$f"
  want 0 attest "$GCA" --strict
fi

if on 7; then
  scene 7 "a judgment about regions: one component's contract and the code HAMR wove from it"
  say "GumboVerusConsistent for Manage Alarm: its GUMBO block in Monitor.sysml against the blessed file, its marker regions in the application file against the promote's copy"
  want 0 attest "$ALIGNED" --strict
  remember aligned_passed "$(bids | sed -n 2p)"
  say "a neighbour's contract is edited in the same model file, and not blessed"
  tweak "$ISL/sysml/Monitor.sysml" "part def Manage_Monitor_Mode_i" 'language "GUMBO" /*{' 'language "GUMBO" /*{\n      // a note in a neighbour'"'"'s contract'
  say "the file as a whole is no longer the blessed one"
  want 1 attest "$MONITOR"
  say "this component's contract is untouched, so its judgment holds"
  want 0 attest "$ALIGNED" --strict
  say "now its own contract: one clause is weakened"
  tweak "$ISL/sysml/Monitor.sysml" "part def Manage_Alarm_i" "lower_alarm_temp.degrees <= upper_alarm_temp.degrees;" "lower_alarm_temp.degrees < upper_alarm_temp.degrees;"
  want 1 attest "$ALIGNED"
  remember aligned_contract "$(bids | sed -n 2p)"
  say "the model is restored"; git -C "$ISL" checkout -- sysml/Monitor.sysml
  cp "$APP" "$APP.keep"
  say "a developer edits the application file outside the markers: their code, recorded and never judged"
  printf '\n// a developer note, outside any marker\n' >> "$APP"
  want 0 attest "$ALIGNED" --strict
  say "and inside a marker region: what HAMR wove is changed by hand"
  tweak "$APP" "// BEGIN MARKER TIME TRIGGERED ENSURES" "// case REQ_MA_2" '// case REQ_MA_2\n        // weakened by hand'
  want 1 attest "$ALIGNED"
  remember aligned_woven "$(bids | sed -n 2p)"
  say "restored"; mv "$APP.keep" "$APP"
  want 0 attest "$ALIGNED" --strict
fi

if on 8; then
  scene 8 "audit: from a verdict to the bytes on both sides and the blessing behind the reference"
  say "the alignment that passed: every clause of the contract and of the woven code, and whether the promote read that same contract"
  want 0 audit "$(recall aligned_passed)"
  say "the weakened contract clause: which clause, and the clause itself as judged and as blessed"
  want 1 audit "$(recall aligned_contract)" --target CompContracts/ma --clause "assume Figure_A_7"
  say "the hand edit inside a marker region"
  want 1 audit "$(recall aligned_woven)" --target RustImpl/ma.woven --clause "case REQ_MA_2"
fi

if on 9; then
  scene 9 "conformance, and what the ledger holds"
  say "the conformance tool on a stored run: its archived term against the template and the recorded instance file"
  want 0 conforms "$(recall mwf_measurement)"
  say "a protocol directory with one path changed by hand, checked before anything runs"
  "$PY" -c 'import sys; p=sys.argv[1]; s=open(p).read(); open(p,"w").write(s.replace("/sysml/Monitor.sysml","/elsewhere/Monitor.sysml"))' "$MWF/asp_args.json"
  want 1 conforms "$MWF" --instance "$INSTANCE"
  concretize > /dev/null
  say "records: $(wc -l < "$CVM_LEDGER_DIR/ledger.jsonl" | tr -d ' ') transactions in $CVM_LEDGER_DIR/ledger.jsonl"
  say "what the promote's reference rests on:"
  "$PY" "$EX/provenance.py" --blessing "$(recall promote)"
  for which in mwf_appraisal gca_appraisal; do
    say "where the goldens of the $which came from, one entry per chain:"
    "$PY" "$EX/provenance.py" "$(recall $which)"
  done
fi

if on 10; then
  scene 10 "the model edit is withdrawn from the working tree (the ledger keeps its history)"
  git -C "$ISL" checkout -- sysml/Regulate.sysml && echo "   Regulate.sysml restored"
fi

echo; [ $FAIL -eq 0 ] && echo "ALL SCENES AS EXPECTED" || echo "SOME SCENES NOT AS EXPECTED"
exit $FAIL
