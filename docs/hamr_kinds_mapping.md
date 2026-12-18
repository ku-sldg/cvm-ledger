# HAMR lifecycle attestation on cvm-ledger

Status: draft, 2026-12-18. For the HAMR team and anyone else mapping the
HAMR assurance process onto the attestation stack. Part 1 describes
cvm-ledger as it is today, enough to read the rest without the
repository's history. Part 2 lays the HAMR development workflow over it in
four stages: the administrator blesses the specifications and the tools,
HAMR generates over the blessed inputs, developers implement what HAMR
could not generate, and verification tools judge the result. Part 3 maps
the first artifact kinds of the formal-process inventory
(santoslab/hamr-formal-process, `design-log/hamr-use-cases.md` §2.7) onto
the protocols of Part 2. Part 4 reconciles the inventory's notion of a
*judgment* with the two notions this stack has, CVM appraisal and ledger
audit. Part 5 lists the gaps on each side and Part 6 the decisions wanted.

The workflow is checked against the HAMR assurance planning repository
(`hamr-assurance-planning`: the attestation answers in docs/12, the
reconciled plan in docs/14, the workflow annotations in docs/15 §5) and
the formal-process pipeline note. Where this document departs from those,
it says so.

Nothing in this document is built. "The offline tooling" means the
protocol-directory compiler that sits outside cvm-ledger: the program that
reads `artifacts.yaml`, `judgements.yaml`, the HAMR reports and the
project tree and writes the four files of §1.2. It does not exist yet.

## 1. cvm-ledger as it stands

### 1.1 What it does

cvm-ledger is a small command-line tool and Python library. It runs a
Copland protocol on the Copland Virtual Machine (CVM), publishes the
signed evidence bundle to a ledger, and has the CVM judge bundles against
a blessed reference. It is the client that HAMR hooks, CI jobs and
administrators call.

```
cvm-ledger measure   <protocol-dir> [--no-publish [-o <bundle-dir>]]
cvm-ledger publish   <bundle-dir>
cvm-ledger bless     <bid> [--note ...] [--supersedes <bid>...]
cvm-ledger provision <protocol-dir>              = measure, then bless
cvm-ledger appraise  <bid> [--against <bid>]
cvm-ledger attest    <protocol-dir> [--against <bid>]   = measure, then appraise
cvm-ledger show      <bid>
cvm-ledger push      <ledger>
cvm-ledger pull      <ledger> [--protocol <id>...]
cvm-ledger backup
```

| Verb | What it does | Ledger records written |
|---|---|---|
| `measure` | draw a 32-byte nonce, wrap the protocol's term (§1.3), run the CVM, publish | `bundle/<bid>` |
| `publish` | publish a bundle directory measured elsewhere; the same package gives the same bid and a duplicate is refused | `bundle/<bid>` |
| `bless` | mark a measurement bundle as the reference for its protocol; by default supersedes the current head of the chain | `blessing/<bid>` |
| `appraise` | have the CVM judge a bundle against the reference; print per-target verdicts | `bundle/<abid>`, `judged_by/<bid>/<abid>` |
| `attest` | `measure` then `appraise`: the hook and CI entry point; the exit code is the verdict | both |
| `provision` | `measure` then `bless`: how a reference comes to exist | both |
| `show` | print a record, its verdict if an appraisal, its provenance view | none |
| `push`, `pull` | replay records and blobs between ledgers (file directory, immudb, or a git clone); the receiving ledger re-checks and re-appraises what arrives (§1.6) | in the target |

Exit codes: 0 every target passed; 1 at least one target refused; 2 the
act could not be performed (CVM error, no reference, unknown bid, ledger
unreachable, invalid directory).

Three things cvm-ledger does not do. It does not resolve artifact
descriptions to files, parse HAMR reports, or read `artifacts.yaml`; that
is the offline tooling, whose output is a protocol directory. It does not
compare a measured value to an expectation itself: every such comparison
is an appraisal ASP run by the CVM (§1.4). And it does not reuse a verdict:
every `attest` re-runs the protocol.

### 1.2 The protocol directory: the whole input

A protocol directory is four JSON files, written by the offline tooling and
only read by cvm-ledger. Its name is the protocol id.

| File | Holds |
|---|---|
| `term.json` | the bare measurement term `M`: a Copland term over ASP invocations, each node stamped with an `ASP_TARG_ID`; no signature, appraisal, nonce or provenance constructs |
| `asp_args.json` | `{asp_id: {target_id: args}}`, the arguments of each ASP invocation (paths, line ranges, file lists); no expected values |
| `session.json` | the attestation session: the evidence type of each ASP and `ASP_Comps`, which appraisal ASP judges each measurement ASP |
| `manifest.json` | the CVM manifest: which ASPs the CVM may run and where |

The one check at load: a target whose args carry an `asp_targid` different
from its key is refused, since the id is what every verdict is attributed
to. Target ids are free strings; the CVM has no target concept, so the
inventory's keys can be the ids as written.

### 1.3 What a run produces

cvm-ledger never runs `M` bare. A measurement run wraps it as

    lseq (bseq left_path cpy (prov M)) SIG        over initial evidence  nonce_evt 1

with the nonce cvm-ledger drew as the initial evidence. `cpy` keeps the
nonce in the package untouched; `prov M` runs `M` and records, beside its
measurements, the CVM's own provenance: digests of its binary, its
version, the four request inputs (manifest, session, term, evidence) and
each ASP binary right before dispatch; `SIG` signs everything. The result
is one signed package whose *bid* is the nonce in hex.

A bundle directory is the run as it happened and nothing derived from it:
`manifest.json` and `request.json` exactly as sent to the CVM,
`response.json` the CVM's output verbatim, and `bundle.json` with the
protocol id, timestamp, tool version and role (`measurement` or
`appraisal`; an appraisal also names the bundle it judged and the
reference it judged against). At publish, cvm-ledger archives the four
request inputs and the response as content-addressed blobs and writes the
`bundle/<bid>` record pointing at them.

An appraisal run takes the judged package as input beside a fresh nonce,
`split (nonce_evt 2) judged`, and runs

    lseq (bseq both_paths (prov (asp hashevidence)) APPR) SIG

`APPR` walks the judged package and, for every measurement slot, runs the
companion ASP that `ASP_Comps` names, passing it the measurement's args
with one addition, the expected value (`golden_b64`, §1.4). Each companion
writes an empty string for pass or a reason for refusal. `hashevidence`
binds the challenge and the judged bytes in one digest, `prov` records the
appraiser's own inputs, and `SIG` signs the lot. The appraisal is a bundle
too, published as `bundle/<abid>` with a `judged_by/<bid>/<abid>` link, and
its verdict is read back through a verified summarizer
(copland-evidence-tools) that attributes every component to the
`asp_targid` of the measurement it judged.

### 1.4 Goldens: the reference bundle is the only source

A protocol's *reference* is the measurement bundle at the head of its
blessing chain: the latest `bless`, each blessing recording which earlier
ones it supersedes. `appraise` takes the reference (or `--against <bid>`),
and for every judged event injects as `golden_b64` the reference's slot for
the same target id. A target the reference does not have gets a value that
cannot match, so a new file, a new binary or an unknown target fails
closed. Protocol directories therefore carry no expected values, and
there is no step that installs any; a reference is simply a measurement
someone chose to bless.

Two kinds of companion read the golden differently. Byte and hash
appraisers (`goldenbytes_appr`, `hashfile_many_appr`) compare the slot to
it. *Live* appraisers (`run_command_hamr_appr`, `run_command_cargo_appr`
and the like) judge the tool's own output, its exit status or result
object, and ignore the golden. A third companion, `magic_appr`, passes
unconditionally: a target given that companion is recorded under the
signature but not judged.

Four more goldens are not slots copied from the reference. The `prov`
block's `input:manifest`, `input:session` and `input:term` slots are
judged against digests that copland-evidence-tools computes from the
reference's *archived documents*, and `input:evidence` against the digest
of the judged run's own archived request evidence. A pass on the first
three means the attester ran the blessed manifest, session and term; on
the fourth, that its input was the nonce as archived. The nonces
themselves are judged by `check_nonce` against the issued bytes. So an
appraisal judges the *configuration* a run happened under as well as its
content, and a protocol directory that differs from the blessed one in any
byte of its term, args or session refuses at `input:term` or
`input:session`, whatever the tree looks like.

**The one limit that matters for Part 2.** Today an appraisal has one
reference, and it must be a bundle of the same protocol: `--against` with
a bid of another protocol is refused. Every golden of an appraisal comes
from that one bundle.

### 1.5 Ledger records

`bundle/<bid>` (a measurement or an appraisal, with its archived inputs,
response, signature, and for an appraisal the verdict, the per-target
components and where each golden came from, `golden_provenance`),
`blessing/<bid>` (with `supersedes`), `judged_by/<bid>/<abid>`, and
`nonce_reuse/...` (an incident record written when two ledgers hold
different packages under one nonce). Three backends hold the same
records: a directory with a hash-chained `ledger.jsonl` beside a `blobs/`
store, immudb, and a git clone of the directory form. Every bundle is
signed and keyed by its nonce; the layout refuses one that is not.

### 1.6 What cvm-ledger checks itself

At `publish` and whenever records arrive by `push` or `pull`, cvm-ledger
checks that the archive describes its package: that the blobs hash to
what the record says, that the package's slot layout is what its term and
session imply, that its key is the nonce the request issued (re-extracted
by the verified tool), that its evidence type recomputed from the archived
term and evidence matches the package, that an appraisal's `input:*`
goldens are the digests of the documents it names, and that a pushed
verdict reads the same under the receiving host's summarizer. A
measurement that arrives by merge is then appraised by the receiving
host's own CVM against its own reference, so a ledger's verdicts are its
own and the pusher's appraisal is kept as the pusher's claim. None of this
compares a measured value to an expectation; that remains the CVM's.

Configuration is by environment (`CVM_LEDGER_*`): the CVM binary, the ASP
directory, a `PATH` prepend for the CVM and the ASPs it forks, the ledger
locator, the verifying key, a backup locator and a state directory.

## 2. The HAMR workflow in four stages

### 2.1 The rule that shapes the protocols

A protocol directory is the unit of three things: the blessing chain (one
reference per protocol id), the bid (one run), and the configuration check
(one blessed term, session and manifest). Two targets therefore belong in
one protocol only if the same party sanctions them at the same moment. The
planning repository names the parties: the administrator sanctions
Model-class files and tool identities; the promotion step's tooling
sanctions generated code; developer-owned code has no sanction and is
judged by tests and proofs; reviewers sign off human judgments (docs/14
§3.3, §2.8). The protocols below follow that partition. Each stage names
its protocols, what `provision` and `attest` mean for them, and what the
appraisal of a bundle establishes.

The audit the workflow exists to support is one statement: *HAMR, and
later the verifiers, ran under blessed specifications and blessed tool
identities, and this signed bundle says so.* Part 2 shows where that
statement is produced (§2.3) and what it rests on (§1.4, the configuration
goldens, and the multi-reference appraisal of §5.1).

### 2.2 Stage 1: the administrator blesses specifications and tools

**Protocols.** One per Model-class file, `model(<file>)`, holding that
file's whole bytes and every region of it that a judgment reads on its
own (`CodegenConfig`, each `CompContracts(c)` block and its report
slices); and one per tool closure, `tools(<Env key>)`, holding `hashfile`
over the binaries and libraries that make up the tool's identity:
`Env.HamrVersion` (the Sireum jar), `Env.SysmlLibs` (the seventeen SysML
library files, a codegen input measured like a tool), `Env.VerusVersion`
(the Verus distribution), `Env.RustToolchain` (the pinned nightly).

**Acts.** `provision model(<file>)/` under the administrator's key is the
bless of that file. It signs the current bytes, not a commit, so a bless at
a review point covers every intermediate commit at once (docs/12 B4).
`provision tools(<Env key>)/` is the explicit tool bless the planning
repository asks for in place of re-provisioning tools as a side effect
(docs/12 D4). Between blesses, `attest model(<file>)/` says whether the
file is still the blessed bytes, and which region moved.

**Why per file.** The HAMR team settled on one blessing bundle per
Model-class file (docs/13 decision 3, docs/12 B3), so that a one-clause
change re-signs one file. A single protocol for the whole model would
make every bless re-sign every file. cvm-ledger supports either; per file
follows the documents.

**What the appraisal establishes.** Question 1 of §4.2 for every model
and tool target: these are the sanctioned bytes. Nothing here judges a
property of the model; that is stage 4's `ModelWellFormed`.

### 2.3 Stage 2: HAMR generates over the blessed inputs

**The gate.** The planning repository's promote begins with a tool gate
that refuses before codegen runs (docs/12 B5). In a Copland term the input
hashes do not gate the run: the order is attested, not enforced (docs/12
D2). So the gate is a workflow precondition made of exit codes,
`attest tools(Env.HamrVersion)/`, `attest tools(Env.SysmlLibs)/` and
`attest model(<file>)/` for every file, each exiting 0, before the
generation protocol is run at all.

**Protocol `codegen`.** One term, measure-then-use inside one signature:

```
lseq( lseq( bseq( inputs ), run_command_hamr( codegen ) ), bseq( outputs ) )

inputs   SysModel/<file> for every model file, CodegenConfig, every CompContracts(c) block,
         Env.HamrVersion, Env.SysmlLibs/<file>
outputs  CodegenReport, Attestation.report,
         GenCode.microkit_system, GenCode.data, GenCode (hashfile_many over the report's
         overwrittenIfExists resources, three file lists),
         CompImpls(c).woven for every c (readfile_marker_range), and from the fresh
         attestation report the woven slices VerusContracts(c).r<k>
```

The input targets carry the same ids as in the stage 1 protocols. The
output lists come from the codegen report rather than a walk because the
kind is *reported*: HAMR says what it owns, and the preserved skeletons it
writes once (`CompImpls(c)` outside the markers, `CompTests(c)`,
`Schedule`) are developer-owned from then on and must not be anchored
(use cases §2.5).

**Acts.** `provision codegen/` after a successful run is the promote: the
bundle becomes the head of the `codegen` chain, and the chain is the
promote history. Nothing is re-provisioned by hand: the outputs' goldens
*are* the output slots of the blessed bundle.

**What the appraisal establishes.** The input components judged against
the stage 1 chain heads: HAMR ran over the blessed model files and under
the blessed tool identities. The live component: codegen exited cleanly.
The `input:*` components: the run used the blessed term, session and
manifest. The appraisal record's `golden_provenance` names the blessing
bid that supplied each golden, so the record reads "generated from model
blessing X under tool blessing Y". That is the audit statement of §2.1,
and it is produced by the CVM, not asserted by the tooling.

**Two corrections to the obvious mapping.** The attestation report is a
HAMR output of trust class *evidence*, with its golden from the last
promote (docs/14 §3.3); it is an output of `codegen`, not a target the
administrator blesses, although the `model(<file>)` slice targets are
derived from it. And the bundle holds the GUMBO slices as inputs and the
woven slices as outputs under one signature with the run between them: it
is the measured form of the `generated-from` relation that the
formalization notes it lacks (use cases §2.4), and `GumboVerusConsistent(c)`
is read from it alone (§3).

**Anchoring between promotes.** `attest gencode/`, a cheap outputs-only
protocol with the same output target ids and no tool run, judged against
the `codegen` head. This is `CodegenInSync` as the planning repository
demoted it, a hash appraisal whose repair is regeneration (docs/14 §4.2).
A refusal names the drifted, missing or added path.

### 2.4 Stage 3: developers implement what HAMR could not generate

**Artifacts.** `CompImpls(c).app_logic`, `CompTests(c)`, trusted stubs,
a hand-edited `Schedule`. Trust class *implementation*: no administrator
reference, no repair; a whole-file drift is a signal refined by the slice
and marker measurements, and the artifact is judged by tests and proofs
(docs/14 §3.3, docs/12 A6).

**Protocols.** None of their own for sanction. These files appear as
*inputs* of the stage 4 protocols with `magic_appr` as companion:
recorded under the signature, attributed by target id, not judged against
a golden. The signed bytes let the consumer attribute a changed verdict
to a changed input, and let the formal-process ledger derive its own
fingerprints from them. The woven regions inside the same files are HAMR
outputs and stay anchored to the `codegen` head through `gencode`
(§2.3), so a developer edit inside a marker region is refused there.

**Human judgments.** `ExternalBodyJustified(c)` (and the review half of
`ScheduleValid`) has no appraiser. What cvm-ledger can record is that a
party signed a measurement of the subject's bytes: `provision impl(c)/`
over the application-logic facet under the reviewer's key. The chain head
is the current sign-off; `attest impl(c)/` refusing later means the
subject changed since. The planning repository's gate accepts a recorded
review for these rows (docs/14 §4.2); this is the recorded review in
signed form. It says which bytes were signed off, never why; the
reviewer's reasons are the consumer's record.

### 2.5 Stage 4: verification tools judge, and the verdicts are recorded

**Protocols.** One per component and tool, `verify(c)`, `test(c)`,
`build(c)`, and one system-wide `tipe` for `ModelWellFormed`. The shape is
the planning repository's woven term (docs/14 §4.1, docs/12 D2):

```
verify(c):  lseq( bseq( Env.VerusVersion/*, Env.RustToolchain/*,
                        CompImpls(c), VerusContracts(c).r*, GenCode(c).bridge, GenCode.data ),
                  run_command_cargo_verus( crate c ) )

tipe:       lseq( bseq( Env.HamrVersion, Env.SysmlLibs/*, SysModel/<file>... ),
                  run_command_hamr( tipe ) )
```

`ASP_Comps`: tool targets and generated inputs to `goldenbytes_appr`,
developer inputs to `magic_appr`, the run to its live appraiser.

**Acts.** `provision verify(c)/` once, to give the protocol a chain head
whose role is only to pin the configuration (the `input:*` goldens are
digests of the head's archived term, session and manifest). Every later
`attest verify(c)/` is one evaluation of `VerusVerified(c)`; the exit code
is the verdict. Nothing is cached: the planning repository's `fresh` class
for proof judgments (docs/14 §4.3) is cvm-ledger's only mode.

**What the appraisal establishes**, by target id. Tool targets against the
`tools(...)` heads: the verifier was the blessed one (a refusal is the
planning repository's *poisoned*, docs/12 C5). Generated inputs against the
`codegen` head: the verification ran over the blessed generation (a
refusal means the generated code moved since the last promote, which is
what the planning repository asks the dashboard to show two commits before
a proof fails, scenario S3). Developer inputs: recorded. The live
component: `VerusVerified(c)` holds (a refusal is *failed*). The `input:*`
components: the blessed configuration. One signature covers the tool
digests and the verifier's output, so a verdict cannot be separated from
the tool that produced it (docs/12 D2).

`TestsPass(c)` and `CodeBuilds(c)` are the same shape with
`run_command_cargo` over `cargo test` and `cargo build`; `ModelWellFormed`
and `ModelIntegrationConstraintsOK` are two `tipe`-shaped protocols
differing in the HAMR subcommand, two protocols because two checkers
establish them (use cases §4 item 14).

### 2.6 The workflow, end to end

| Workflow step (docs/15 §5) | cvm-ledger acts | Chain that moves |
|---|---|---|
| `SysModeling.5` type-check | `attest tipe/` | none |
| `SysModeling.AP1`, `CompGUMBOSpec(c).AP1` review | `provision model(<file>)/`, administrator's key | `model(<file>)` |
| tool upgrade sanctioned | `provision tools(<Env key>)/`, administrator's key | `tools(<Env key>)` |
| `CodeGen` preconditions | `attest tools(...)/`, `attest model(...)/` all exit 0 | none |
| `CodeGen.2` generate (promote) | run `codegen/` through cvm-ledger; `provision codegen/` on success | `codegen` |
| `CodeGen.3` verify output | `appraise` of the codegen bundle (inputs blessed, run clean); `attest gencode/` | none |
| `CompDev(c).2`, `.3` implement, test | nothing; the files are recorded as stage 4 inputs | none |
| `CompDev(c).4`, `.6` test, verify | `attest test(c)/`, `attest verify(c)/` | none |
| `CompDev(c).AP2` sign-off | `provision impl(c)/`, reviewer's key | `impl(c)` |
| any commit (hook) | `attest ... --no-publish` for the cheap anchoring protocols; exit codes only | none |
| CI | the same with publish; `push` to the shared ledger, whose receiving host re-appraises | none |

Scenario S3 of the planning repository (a contract clause weakened,
codegen and Verus re-run) reads off this table: `attest model(<file>)/`
refuses at `CompContracts(incrementer)` until the administrator
re-blesses; the gate then passes and `provision codegen/` promotes;
`attest verify(incrementer)/` refuses on its generated inputs until it is
re-run against the new `codegen` head, then passes or fails on the live
verdict.

## 3. The first artifact kinds, mapped

The first four heads of the inventory (rows 5, 6, 8, 10 of `hamr-use-cases.md`
§2.7), placed in the protocols of Part 2.

| Kind | Measured in | Target ids | ASP, appraiser | Golden from | Read by (first-round judgments) |
|---|---|---|---|---|---|
| `SysModel` | `model(<file>)` per file; input of `codegen`, `tipe` | `SysModel/<relpath>` | `readfile`, `goldenbytes_appr` | the file's `model` head | `ModelWellFormed`, `ModelIntegrationConstraintsOK`, `CodegenInSync`, `ScheduleValid`, `GlueCodeAligned(c)`, `TestInfraAligned(c)`, `MicrokitSystemAligned` |
| `CodegenConfig` | `model(Isolette.sysml)`; input of `codegen` | `CodegenConfig` | `readfile_range` over the directive lines, `goldenbytes_appr` | the file's `model` head | `CodegenInSync` |
| `CompContracts(c)` | `model(<file>)`; input of `codegen` | block `CompContracts(<idPath>)`; report slices `CompContracts(<idPath>).r<k>` | `readfile_range`, `goldenbytes_appr` | the file's `model` head; the slice positions come from `Attestation.report`, whose golden is the `codegen` head | `ContractWellFormed(c)`, `GumboVerusConsistent(c)` |
| `GenCode`, `.microkit_system`, `.data` | output of `codegen`; `gencode` | `GenCode`, `GenCode.microkit_system`, `GenCode.data`; `CodegenReport` first | `hashfile_many` with the report's file lists, `hashfile_many_appr`; `hashfile` for the report | the `codegen` head | `CodegenInSync`; the facets by `ScheduleValid`, `MicrokitSystemAligned`, `VerusVerified(c)`, `TestsPass(c)`, `CodeBuilds(c)` |

Notes on the table.

- **Whole bytes for the model**, not a digest, because the formal-process
  resolver derives its views (`req_tags`, comment-stripped) from signed
  bytes (pipeline note, stage 2) and the archived response is where
  cvm-ledger keeps them. An added model file is a new protocol directory,
  which has no chain until the administrator provisions it.
- **Derivability is by construction.** A slice and the file it lies in are
  slots of the same blessed run over the same tree, so no appraiser has to
  prove the slice golden derives from the blessed bytes.
- **Containment is measured twice.** The directive and the contract block
  refuse on their own and `SysModel/<file>` refuses with them: the upward
  closure the inventory's §2.7 assumes.
- **`GumboVerusConsistent(c)`** reads the `codegen` bundle: its GUMBO
  slices (inputs) and woven slices (outputs) under one signature, with the
  inputs judged against the `model` heads. A pass means the woven clause is
  HAMR's translation of the blessed GUMBO clause, by the measured tool.
- **Target-id grammar**, proposed for the offline tooling and the consumer:
  the key as the inventory writes it; `<key>/<relpath>` for a key spread
  over files; `<key>.r<k>` for the `k`th reported region (the planning
  repository's naming, docs/14 §3.1); `Env.<Tool>/<relpath>` for a member
  of a tool closure. cvm-ledger imposes nothing on ids beyond the
  stamped-id guard of §1.2.

The remaining rows (`GenCode(c)` with its facets, `VerusContracts(c)`,
`GumboxOracles(c)`, `CompImpls(c)` with its facets, `CompTests(c)`,
`Schedule`, the `Env.*` keys) follow once Part 2 is agreed; Part 2 already
places most of them.

## 4. Judgments, appraisal and audit

The inventory has one notion, the judgment: a predicate on states,
declared once as a family with a form, instantiated per index, with a
dependency row (`deps j`), a meaning (`holds j`), an `establish` step whose
evidence is a trusted assessment, membership in `σ.ledger` when recorded,
and invalidation when a step writes an artifact in its row. cvm-ledger has
two: CVM appraisal (§1.3, §1.4), a per-slot verdict written by a companion
ASP inside a signed run, and ledger audit (§1.6), the checks the tool
makes before it records or merges a bundle. Neither is a judgment, and the
reconciliation is to say which part of a judgment each supplies.

### 4.1 Vocabulary

| Inventory (`hamr-use-cases.md`) | cvm-ledger | Note |
|---|---|---|
| artifact kind, instance | target id in a protocol directory; several ids with a shared prefix when the key spans files or regions | the stamped `asp_targid` |
| `Env.*` pseudo-artifact | a `tools(<Env key>)` protocol, and the same targets woven into every protocol that runs the tool | a string content type becomes digests under the signature |
| judgment family with a form | a protocol directory's term shape: which ASPs over which kinds, in which order, with which appraisers | the form's roles are the target set; the relation is `ASP_Comps` plus, for tool judgments, the `run_command_*` target |
| judgment instance `j` | a declared subset of the target ids of one or more protocols, read from their latest appraisal | not a cvm-ledger object; §4.4 |
| `deps j` | the measured targets of `j`'s protocol, tool closures included | §4.3 |
| `holds j`, tool-assessed | the live appraiser's verdict on the `run_command_*` slot | `ModelWellFormed`, `VerusVerified(c)`, `TestsPass(c)`, `CodeBuilds(c)` |
| `holds j`, hash-assessed (the planning repository's `GenCodeAnchored`, `ModelBlessed`) | `goldenbytes_appr` or `hashfile_many_appr` against a chain head | out of the inventory's first round as judgments; in cvm-ledger they are what makes every other verdict *current* (§4.2) |
| `holds j`, human-assessed | a blessing of a measurement of the subject under the reviewer's key | §2.4 |
| `establish` step | `attest` exiting 0, or `bless` | the bundle is the step's evidence |
| `j ∈ σ.ledger` | `bundle/<bid>` with a passing `judged_by/<bid>/<abid>`; for sanction, `blessing/<bid>` at the chain head | |
| invalidation by a step's write set | not modelled; the next `attest` measures and refuses | §4.3 |
| golden, bless, promote (use cases §1.3) | a chain head's slot; `provision model(<file>)/` under the administrator's key; `provision codegen/` after regeneration | one mechanism, several chains and keys |
| fingerprint, normalization | the measured slot under the signature; normalization is the consumer's view over the archived bytes | |
| `holds_congr` | the appraisal verdict is a function of the judged slots and the injected goldens, by the CVM's determinism | |

### 4.2 Two questions, not one

A judgment's verdict answers *does the property hold of the current
content*. A cvm-ledger appraisal answers two questions per target and
keeps them apart by target id:

1. **Is this the sanctioned content?** Every `goldenbytes_appr` and
   `hashfile_many_appr` component, the two `check_nonce` components and
   the four `input:*` components. A pass means, by chain: the bytes the
   administrator blessed; the bytes the last promote produced; the tool
   that was blessed; the blessed configuration, answering the issued
   challenge. In the inventory's terms this is the *currency* of a
   participant, not the judgment's meaning.
2. **Does the property hold?** The live `run_command_*_appr` component, or,
   for a human judgment, the existence of a blessing. This is `holds j`.

The inventory's first round admits only judgments of the second kind and
puts the first kind out as evidence or policy. So appraisal is not
judgment. Every first-round tool judgment runs as a protocol whose
components answer question 1 for each participant and question 2 once, in
one signed package; the consumer reads `holds j` as "every component
passes" and attributes a refusal to the participant that moved. A refused
tool target with a passing live component is a verdict produced by an
unblessed tool (*poisoned*); a refused generated or model target with a
passing live component is a verdict true of other bytes than the
sanctioned ones (*stale* or *provisional*, docs/14 §2.4). Both are exit 1
to cvm-ledger and distinct statuses to the consumer.

### 4.3 The dependency row and the write set are both mechanical here

The inventory's central claim for its increment 07 is that the row equals
the participants once every role is listed, with a congruence obligation
catching a forgotten role. In cvm-ledger the row *is* the protocol's target
set: a participant that is not a target cannot change the verdict, and a
target that is not a participant is a row entry the form forgot. The
`input:term` component then makes the row itself part of the judged
state: a protocol that gains or loses a target refuses until re-blessed,
which is what the inventory wants of architecture evolution.

Invalidation is the other half. The inventory is content-blind by design:
a step writes a set of artifacts and every judgment reading one is
invalidated, and its §2.5 says what that costs at regeneration and that
fingerprints would fix it later. cvm-ledger is content-exact and
step-blind: it has no steps and no write sets, only measurements, and two
measurement bundles of the same protocol give, by slot comparison per
target id, exactly the artifacts whose bytes changed between them. That is
a write set honest at the finest granularity the protocol measures, closed
upward by the containment measured twice. So the write set need not be
declared by the editor: the consumer can derive it from the ledger as the
per-target diff between a chain head and the latest measurement, and a
regeneration that reproduced a file byte for byte writes nothing. The
inventory's later "no-op writes by content equality" is a change in where
the write set comes from, not in its semantics.

Two things this does not give. The at-risk flag through `generated-from`
is a consumer rule over the diff, although the `codegen` bundle now
records the relation itself. And a judgment on judgments, the assurance
conjunction of `GumboVerusConsistent(c)` with `VerusVerified(c)`, is a
consumer conjunction over components of two protocols.

### 4.4 What a judgment instance is, operationally

A declaration owned by the offline tooling or the consumer, never by
cvm-ledger. The planning repository's `judgements.yaml` already has a
`protocol` field per judgment and names shared measurement protocols in
`reads`; here `reads` is the primary mechanism:

    judgment:   VerusVerified(incrementer)
    protocol:   verify(incrementer)
    verdict:    verify(incrementer): VerusVerified(incrementer)        (live)
    currency:   tools(Env.VerusVersion), tools(Env.RustToolchain): Env.*/*
                codegen: VerusContracts(incrementer).r*, GenCode(incrementer).bridge, GenCode.data
    recorded:   CompImpls(incrementer)

Its status is read from the ledger: the heads of the named chains (the
sanctioned state), the latest measurement of `verify(incrementer)` and its
`judged_by` appraisal (the current state), and the named components'
results. The `show` printer and the verdicts JSON are the interface this
reading needs: per component, the target id, pass or fail, the reason and
the archived slot; per appraisal, the reference bids and the `input:*`
results. The appraisal record already stores the components and
`golden_provenance`; the printed format is not yet settled.

### 4.5 Ledger audit is about evidence, not judgments

The checks of §1.6 are not judgments in the inventory's sense and should
not be presented as any. They are the integrity of the evidence artifacts
the inventory puts in rows 17 to 21 and defers to its provenance
increment: that a record of an `establish` step points at the package it
claims, that the package is the run it claims, and that the run happened
under the blessed configuration. On merge the receiving host adds its own
appraisal of every merged measurement against its own chain heads, so a
ledger's verdicts are its own and the pusher's are kept as the pusher's
claim.

The planning repository's derived-appraisal rule (docs/14 §2.5) asks that
a bundle be accepted at a later state only if its protocol and session are
measured inside it, a fresh measurement equals the recorded one, and the
judgment is declared cacheable. The first condition is met by the
`input:*` components, more strongly than asked; the second is `attest`;
the third has no counterpart, because cvm-ledger reuses no verdict and
whether an unchanged-input verdict may be carried forward is the
consumer's status algorithm over the per-target slots of §4.3. The
consumer's `establish` step can cite a `judged_by` record and rely on
three facts without re-deriving them: the appraisal is CVM-signed, the
archive it reads is the one the signature covers, and the attester ran the
blessed term, session and manifest. Everything above that, which judgment
the components make up, whether a refusal is staleness or failure, what a
comment edit means, is the consumer's reading, and should stay there.

## 5. Gaps

### 5.1 cvm-ledger

1. **Goldens from several references in one appraisal.** Stages 2 and 4
   judge a bundle's targets against several chain heads: `codegen` takes
   its input goldens from the `model(<file>)` and `tools(...)` heads;
   `verify(c)` takes tool goldens from `tools(...)`, generated inputs from
   `codegen`, and its configuration from its own head; `model(<file>)`
   takes the report golden from `codegen`. Today one reference of the same
   protocol is allowed (§1.4). The change: a `references.json` in the
   protocol directory mapping target-id patterns to protocol ids whose
   chain heads supply the goldens, with `--against <protocol>=<bid>` as
   the override, the protocol's own head for the rest, fail-closed where
   none covers a target, and one `golden_provenance` entry per reference
   used. This is the one structural change the workflow needs.
2. **Per-party keys.** The planning repository requires three evidence
   classes, unsigned, runner-signed and administrator-signed, and gates
   that accept by class (docs/14 §2.8). cvm-ledger signs every bundle with
   one key and records the signer as a label. Until `sig` and `sig_appr`
   take a key from the session and `PubKey_Mapping` is consulted,
   "blessed by the administrator" is a procedural fact, as the planning
   repository already says of the stack (docs/12 B2). The workflow of Part
   2 is laid out so that the keys slot in without other change.
3. **A read interface for the consumer.** The resolver needs signed bytes
   for its derived locators and the status algorithm needs per-target
   slots and verdicts (pipeline note, stages 2 and 6). The bytes are in the
   blob store and the components in the appraisal record; the printed
   format of `show` and the verdicts JSON is unsettled.
4. **Project-relative rooting.** `hashfile_many` resolves a relative `root`
   against the ASP's working directory; `readfile` and `readfile_range`
   take a `filepath`. An absolute path in any arg makes the blessed
   configuration machine-specific (§1.4), so a bundle from another host
   refuses at `input:term` and a merged measurement refuses again on
   re-appraisal. The offline tooling must emit project-relative paths and
   `attest` must run from the project root, or the session must carry the
   root. The planning repository lists this as action item 4.
5. **Optional.** A tree or commit binding inside the signature (docs/12 B2
   suggests a measured `git rev-parse` target); an offline
   `verify <bundle-dir>` for an auditor with no ledger.

### 5.2 Offline tooling and the HAMR side

6. **The protocol-directory compiler** from `artifacts.yaml`,
   `judgements.yaml` and the two HAMR reports does not exist: the package
   glob, the directive range, the GUMBO-span scan, the report-derived
   slices and file lists, the tool closures, and the `references.json` of
   item 1.
7. **Protocol grouping.** docs/13 decision 1 defaults to one protocol per
   judgment instance with shared measurement protocols in `reads`. Part 2
   makes the shared protocols primary and the judgment a declared subset of
   their targets (§4.4). The decision should be revisited to say so.
8. **HAMR asks unchanged**: `compute_cases` slices in the attestation
   report (G1), line positions documented as authoritative, per-resource
   hashes and a run id in the codegen report (R-1, R-2, R-5), deterministic
   generation or a stated normalization (F9), and whether the proof
   modules are regenerated on every run.
9. **`TestsPass(c)`.** `run_command_cargo` and its appraiser exist; whether
   the appraiser reads `cargo test`'s summary is to confirm.
10. **The environment the ASPs run in.** `run_command_hamr` and
    `run_command_cargo_verus` resolve their tools from `PATH`; the tool
    the term hashes and the tool `PATH` runs must be the same binary. The
    offline tooling should write the resolved paths into `asp_args.json`
    so that the blessed term says which.

## 6. Decisions wanted

1. The four-stage workflow of Part 2 as the frame for the remaining
   mapping, with protocols grouped by sanctioning party (§2.1) and judgment
   instances as consumer-declared subsets of target ids (§4.4).
2. Multi-reference appraisal (§5.1 item 1) as a cvm-ledger change, and its
   form: `references.json` in the protocol directory, or `--against`
   repeated.
3. Per-file `model(<file>)` protocols (§2.2), following docs/13 decision 3.
4. The target-id grammar of Part 3.
5. Where the project root lives (§5.1 item 4): the working directory, or
   the session.
6. Whether the `show` printer and verdicts JSON should be settled now
   against the reading of §4.4.
