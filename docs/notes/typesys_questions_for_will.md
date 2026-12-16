# Two type-system questions (for Will)

Context: cvm-ledger now type-checks every package with copland-evidence-tools'
`TypeCheck` (`typeof_fix` over the elaborated term), and is moving the
nonce to a requester-issued `nonce_evt` (cvm-ledger `docs/design.md` §14).
Both surfaced places where `typeof` and the CVM disagree. Neither is urgent
for the CVM as it stands; both block the nonce design.

## 1. `tc_extend_in_none`: must an InNone ASP receive empty evidence?

**The rule** (`TypeSys.v`, `tc_extend_in_none`) requires
`evt_stack_denotation G e 0`: an ASP declared `EXTEND n InNone` may only be
applied to empty evidence. The comment above it argues the other way
("you may take in nothing, in which case you are just strictly extending
without input ... technically possible and doesn't break anything, so we
allow it") and then keeps the strict premise; the relaxed branch of the
decision procedure is written and commented out (`TypeSys.v:2689`).

**What disagrees with it.** `eval_asp` (`Term_Defs.v:167`) gives
`asp_evt p params e` for every `ASPC` with no condition on `e`, and the CVM
reads neither `InNone` nor `InAll` at runtime, so the CVM runs such terms
and its evidence-type theorem (`cvm_evidence_type`, against `eval`) holds
for them. Confirmed 2026-12-15: `lseq hashfile hashfile` over empty input,
with `hashfile` declared `EXTEND 1 InNone` as HAMR's sessions declare it,
runs on the CVM to a signed 13-slot package that `TypeCheck` refuses.

**Why it bites now.** With the nonce as initial evidence, every
measurement ASP has evidence in front of it: `prov_elab` puts the
provenance stack on an empty path, but `measure` wraps each ASP as
`bseq right_path (prov:asp) (asp a)` and hands `a` the evidence. So every
HAMR measurement term over a nonce is ill-typed under the strict rule, and
the CVM runs it anyway.

**Options we see.**
- Relax the premise (drop `evt_stack_denotation G e 0`), as the comment
  already argues; uncomment the branch. Determinism is unaffected, since
  InNone and InAll are told apart by the declared type, not the evidence.
- Keep the rule and declare measurement ASPs `InAll`. Types, but says
  something false: `hashfile` does not read the evidence in front of it.
- Keep the rule and type-check at CVM intake, so the CVM refuses what
  `typeof` refuses. Then "well-typed" is a property of every package by
  construction rather than a discipline tools impose.

**Related.** There is no theorem relating `typeof` to `eval` in the current
`TypeSys.v` (a June commit message names `typeof_sound_wrt_eval`). A
statement "typeof G p e t e' -> eval G p e t = res e'" would make the
ledger's type check exactly the premise of the CVM's evidence-type theorem.

## 2. `tc_appr_nonce` hard-codes `check_nonce` as REPLACE

**The rule** (`TypeSys.v:1005`) requires
`(asp_types G) ![ check_nonce_aspid ] = Some (ev_arrow (REPLACE 1) attrs)`.
The sibling companion rules (`tc_appr_asp_replace`, `tc_appr_asp_extend`)
read the companion's declared `fwd` from `asp_types` and admit either.

**What disagrees with it.** The CVM's `well_formed_context`
(`cvm/theories/Verification.v:671`) declares `check_nonce`
`EXTEND 1 InAll`. Whichever a session declares, one artifact is off.

**Why REPLACE is a problem for us.** REPLACE means the companion's output
stands in for the slot it judged: after APPR the nonce bytes are gone from
the RawEv and only `check_nonce`'s verdict remains. The ledger keys an
appraisal record by the appraiser's own nonce, which enters as input
evidence beside the judged package and is therefore appraised. Under
REPLACE that key exists in the signed appraisal package only inside the
`hashevidence` digest, so it cannot be extracted; under EXTEND the CVM
retains the judged bytes beneath the verdict and the key survives. (The
judged measurement's nonce also vanishes under REPLACE, harmlessly, since
it lives in the measurement record.) And because the rule hard-codes
REPLACE, a session that declares `check_nonce` EXTEND makes APPR over any
nonce ill-typed: we cannot choose EXTEND without a spec change.

**Ask.** Have `tc_appr_nonce` read `check_nonce`'s declared type from
`asp_types` like the other companion rules, and align `well_formed_context`
with whatever the sessions declare. We would declare EXTEND.

## Also in this design, not a question

`GlobalContext` gains `nonce_args : Map N_ID ASP_ARGS`; `appr_procedure'`
and `tc_appr_nonce` look up the nonce id and emit `check_nonce` with those
args (today `check_nonce_params` is fixed empty), the way a judged event's
args reach its companion. A nonce with no entry is ill-typed for APPR. The
`prov:*` context merge now lives in copland-spec `Prov_Context.v` (local
commit `eebfc89` on `feature/prov`) so evidence-tools and the CVM share it.

## Answers (Will, 2026-12-16)

1. **Intentional.** The CVM is the permissive runtime and will run more
   phrases than `TypeCheck`'s typing rules allow; `typeof` is not enforced
   by the CVM. Our phrases should nonetheless type-check, and the
   measurement phrase should be shaped so the nonce is not passed to each
   measurement ASP while still being signed alongside them.
   *Design response:* `lseq (bseq left_path (asp nonce_hold) (prov M)) SIG`
   over `nonce_evt 1`, one `SIG`; `nonce_hold` is a ledger ASP (EXTEND 1
   InAll, companion `magic_appr`) that parks the nonce, since the term
   language has no identity phrase; `prov M` runs on the empty side.
   Restoring `CPY` to Copland would remove the ASP and its slot; to be
   re-evaluated later. `tc_extend_in_none` is not relaxed; no session
   declares a measurement ASP InAll; the ledger keeps its pre-run
   `check_term_typed`.
2. **Agreed: `check_nonce` becomes `EXTEND 1`.** The hard-coded REPLACE in
   `tc_appr_nonce` changes to `EXTEND 1`. The type stays fixed by the spec;
   clients do not specify a custom evidence type for a built-in appraisal
   ASP. This agrees with the CVM's `well_formed_context`.

## Found 2026-12-16, landing the ledger change

3. **ASP_ARGS equality is structural.** Typing `check_nonce` over a nonce
   compares the event's args with `check_nonce_params (nonce_args G ![ n ])`
   as JSON objects, so two sessions equal modulo key order type a package
   differently. cvm-ledger sends sessions in canonical key order to stay in
   step with what it archives; the type system could instead compare
   `JSON_canonicalize` of both sides.
