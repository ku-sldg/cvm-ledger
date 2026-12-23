# Working notes: decisions on docs/18 (hamr-assurance-planning), 2026-12-22

Running record of Adam's decisions on John Hatcliff's
`docs/18-declaration-schemas-compared.md` (written against cvm-ledger `7ef2b38`).
The reply was drafted from these notes and pushed as `docs/19-declaration-schemas-reply.md` of
`santoslab/hamr-assurance-planning` (commit `1074385`).

## Decisions

1. **Strategy and instance data are separated (§8.6 Q1, §8.4 item 1). ACCEPTED.**
   - `artifacts.yaml` becomes a specification blessed once per HAMR release;
     every installation of that release shares the blessing (confirmed).
     It describes artifact classes (templates) and covers every
     attestation-relevant artifact generated or developed in a HAMR workflow,
     possibly every artifact.
   - A separate tool or translation step maps the templates to the concrete
     file instances of a given project.
   - The instance data is derivable from the blessed model and the codegen
     report, so the project instance file can be a generated artifact anchored
     to the promote, with no approval of its own.

2. **The content-class table is part of what is approved (§8.6 Q2). ACCEPTED, and widened.**
   - Abstract artifact descriptions are mapped to *protocol templates*: the
     Copland protocol, the ASP implementations and the CVM configuration, but
     WITHOUT project-specific ASP arguments.
   - That mapping, from abstract artifacts to the protocol templates that
     measure them, is what is blessed, once per HAMR release.
   - Consequence to work out: today a protocol's blessed configuration
     includes its arguments (paths, file lists, target ids are inside the
     term the CVM digests). Blessing a template means the configuration
     check must separate the template from the arguments.

3. **One acceptance per judgment family, not per instance (§8.6 Q3). ACCEPTED.**
   - A judgment family (`VerusVerified(c)`, `GumboVerusConsistent(c)`, …) is
     reviewed and blessed once, with the templates of decision 2, in the same
     per-release blessing.
   - No per-component (per-thread) blessing by a protocol author. The same
     holds for the other indices: per model file, per clause.
   - Consequence to work out: `protocol: blessed` must mean "this run is an
     instance of the blessed template", not "equals a blessed run of this
     same instance". The current per-chain blessing of a `judge/` measurement
     goes away or changes meaning.

4. **Identifiers: John's §5 proposal. ACCEPTED in full.**
   - The short component name is the id: `incrementer`, not
     `incrementer_incrementer`; the crate name is derived from it.
   - Artifact ids take our `Kind/instance.facet` form; judgment instances
     likewise (`VerusVerified/{c}`).
   - The dot stays, with the kind-decides rule: a kind whose instances are
     files takes everything after the slash as the path
     (`SysModel/Regulate.sysml`); a kind whose instances are components takes
     `instance.facet` (`CompImpls/incrementer.woven`). Kinds are declared, so
     an id is always parseable.
   - Tools are `Tool/…`; the model libraries are `SysLib/…`, an input.
   - One judgment name across all three sources: `VerusVerified(c)`.
   - The spelling is *judgment*.
   - To say in the reply (not one of the four): our `CodegenInSync` and
     `GenCodeAnchored` already name the two halves John's §6 asks to be named;
     the formalization's `CodegenInSync` is their conjunction.

5. **Conformance is checked on every protocol, by a separate tool, outside the CVM (§8.6 Q4). DECIDED.**
   - Yes to John's question: the check applies to every protocol, compiled or
     hand-written; "by construction" is dropped.
   - The check does NOT belong inside the CVM. The CVM records the protocol
     it ran and its configuration, through the existing prov mechanism.
   - A separate tool checks conformance to the approved protocol template.
   - Not adopted: a new CVM slot over the term's skeleton (the "in-CVM"
     option of the walk-through).
   - Consequences to work out: (a) the chain of trust is signature → prov
     digests of the run's documents → the archived documents → the
     conformance tool → the blessed template; (b) the `input:*` slots then
     only need to tie the archive to the run (as `input:evidence` does
     today), no longer to a blessed run of the same instance; (c) where the
     tool lives, who trusts it, and how its result is recorded.

6. **Developer code is recorded, not blessed (gap 5). DECIDED.**
   - The mapping document's reading (§2.4) stands; the ontology draft's
     `established: blessed, by: developer` for `CompImpls` is the error.
   - Developer code is measured and signed as an input of the judgments
     that read it, under the always-pass companion, and judged by its tests
     and proofs, never against an approved copy. An ordinary edit refuses
     nothing and needs no blessing.
   - Consequences to work out: a third `established` value (`recorded`);
     the recording guard, now confined to a promote's own outputs, admits
     artifacts declared that way; `Complete` has no head obligation for
     them; the `bless-component` act leaves `workflow.yaml`.
   - `CompTests`, `Scaffold` and `Schedule` are recorded too (confirmed).
   - PROVISIONAL for those three: revisit if they turn out to have
     different semantics from developer code. Known reasons they might:
     `Scaffold` holds `Cargo.toml` and the toolchain pins, and an edit
     there can change a build or a proof (John's §6); a `Schedule` has a
     validity judgment with a review half (`ScheduleValid`).
   - Unchanged by this: the woven region inside the same file stays
     anchored to the promote (gap 11); a human sign-off is a real blessing
     under the reviewer's key (gap 9).

7. **The woven region: one bytes measurement, judged by a region-aware companion (gap 11). DECIDED.**
   - The file that holds woven regions (a component's `_app.rs`) is measured
     once, whole, as `bytes`.
   - Its companion is region-aware: the current file bytes are the evidence,
     the promote head's bytes of the same file are the golden, passed as the
     appraisal argument. It cuts the marker regions from both and passes only
     when every region matches, ignoring everything outside the markers; a
     refusal names the region.
   - So: developer code is recorded (decision 6), except that the generated
     regions inside it are anchored to the promote, by the stack, in one
     measurement. The verdict's `anchored` reflects it.
   - Later tools may still derive finer things (clauses) from the same
     archived bytes.
   - Not adopted: a measured artifact per marker region (option B); a
     consumer-only comparison (plain option A).
   - Set aside, to explore later as its own issue: confidentiality of whole
     application source in a replicated ledger.
   - To build: a new appraiser in asp-libs (the marker matching exists in
     `readfile_marker_range`); an ASP id for this file kind so it can carry
     that companion; the promote records the same file under a recording id.
   - Consequence for the ontology: this replaces `CompImpls/{c}.woven` as a
     view of a `digest-map`; the file is `bytes`, and the woven regions are a
     property of how it is judged, not a separate measured artifact.

8. **The promote is mechanical and is not gated on blessing (§8.6 Q5, and the workflow). DECIDED.**
   - The only human approval when the model changes is the administrator's
     blessing of the model. The administrator does not bless promotes.
   - A codegen run records what it read and what it wrote under one
     signature, and its head advances on ONE condition: HAMR exited cleanly.
     A failed run never becomes the reference.
   - Codegen is NOT gated on its inputs matching blessed heads. The run's
     appraisal still reports `anchored`; it does not decide whether the head
     advances.
   - Codegen is NOT gated on `ModelWellFormed`. That judgment is still
     measured and checked; it gates nothing here.
   - Two notions, now separate: *reference* (what codegen last produced;
     generated code on disk is anchored to it) and *sanctioned* (that run's
     inputs were the blessed model, libraries and tool: `CodegenInSync`,
     established afterwards by comparison, an obligation of `Complete`).
   - Blessing may follow codegen: if the administrator later blesses the
     bytes a promote already read, the comparison holds with no second run.
   - The promote head is advanced by a pipeline party with its own key, so a
     mechanical act is distinguishable from a human sanction (proposed in
     the walk-through; not contradicted, not separately confirmed).
   - Answer to John's Q5, first half: adding a component needs ONE approval,
     the administrator's blessing of the changed model. Nothing about
     strategy, templates, protocol instances, the instance file, or the
     promote. Second half: the other components' references remain usable
     (chains are per artifact); judgments reading a shared file that was
     re-blessed must be re-run, with no approval.
   - Consequences to work out: `workflow.yaml`'s `promote-codegen` loses its
     `ModelWellFormed` and `ModelSanctioned` requirements and its
     administrator; the example's scene 5 and the design text ("blessed only
     when its inputs are anchored") change; `bless`/advance of a promote
     checks the result slot only.

9. **The instance file stays in the design as an intermediate artifact. DECIDED, for now.**
   - "Instance file" = the project-specific half of decision 1: the
     component list, which concrete files instantiate each artifact template
     and where, and the values a protocol template leaves open (John's
     "project file", his layer 3).
   - It is not computed on demand and discarded; it is an artifact a later
     tool reads.
   - A second tool takes the instance file and populates the ASP arguments,
     turning protocol templates into concrete protocols. It need NOT be
     trusted: the conformance tool checks its output on both halves, the
     shape against the blessed template and the arguments against the
     instance file (confirmed).
   - The tool that derives the instance file is trusted, per release, or
     backed by a simpler validator; checking its derivation in full is
     the same computation as running it (confirmed).
   - Noted: the instance data has two origins. Known before codegen: the
     model files, the libraries, the tool's location (from the project
     layout; needed before the model can be blessed). Known after codegen:
     components, generated files, marker regions (from the codegen report).
     Only the second part can be anchored to a promote.
   - Tool chain as it now stands: (T1) derive the instance file from the
     project layout and the codegen report; (T2) concretize the templates
     with it; (C) the conformance tool of decision 5 checks every concrete
     protocol.

10. **A judgment may name a view as a target; the parent file is what is measured (gap 10). DECIDED: option 3.**
   - The target id is the view (`CompContracts/{c}`). The parent file is read
     once, whole, as `bytes`. A region-aware companion judges only the
     view's region, against the parent's reference: the blessed head for a
     view of a blessed file, the promote head for a view of generated
     content.
   - One row per judgment, at the granularity of the claim. No second
     `reads` list, no consumer-side cutting. This is the alternative John
     offers at the end of his §4, and it answers his "decide it on purpose".
   - Decision 7 (the woven region) is one instance of this rule.
   - Staleness is handled inside the stack: re-appraising a stored
     measurement against a moved head costs no tool run; it passes when the
     judgment's region is unchanged and fails when it changed.
   - How a target is judged follows from its declaration: blessed, against
     its own chain; generated, against the promote; recorded, against
     nothing; a view, its parent's reference on the region only.
   - A tool that reads whole files keeps whole files as targets
     (`ModelWellFormed`). A narrow row is a promise about what the judgment
     depends on, reviewed once per release with its template.
   - Not adopted: files only (option 1); two rows with a consumer overlay
     (option 2, John's `overlay.yaml` `reads`).
   - To build: a trusted cutter per region kind, shipped with the release
     (marker regions; GUMBO blocks located by part definition); the
     component travels as an argument so the companion knows the region.
   - Exposed by the sketch, to say in the reply: `GumboVerusConsistent/{c}`
     has a third condition, that the promote ran over the same contract
     region (the in-sync comparison at region granularity); the template
     should name it. And `VerusVerified/{c}` reads the application file
     under two declarations (recorded; woven anchored) in one measurement.
   - Shape of a judgment template, as shown to Adam and accepted: `claim`;
     `evidence` with `targets` (views allowed), `commands`, `requires`,
     `protocol` naming the per-release template; `premises`. Families are
     written with `{c}`; nothing project-specific appears.

11. **Per-clause results: per-component judgments, clause detail in the refusal, per-clause audit by command (gap 2). DECIDED.**
   - Terms: a *contract* is a component's whole GUMBO block
     (`CompContracts/{c}`); a *clause* is one named assumption, guarantee or
     case inside it. A contract's clauses are spread over several marker
     regions of the application file.
   - A judgment is per component and covers the whole contract and the whole
     woven regions. No judgment, run, chain or record per clause.
   - The region-aware companion cuts at clause names, found by content in
     both the model and the woven code. A refusal names the clauses that
     differ, in a structured form, and flags a difference outside any clause.
   - It is our appraisal result, not HAMR's verdict. "A clause failed" is a
     byte comparison: against the blessed model, against what the promote
     wove, or the promote translated a different version than is now
     blessed. That HAMR translates correctly is a premise.
   - HAMR's attestation report supplies only the clause names, through the
     instance file, so results can be labelled and a consumer knows the full
     list. A pass covers every listed clause; a short list cannot cause a
     false pass, only an unlabelled difference.
   - Per-clause evidence is obtained by the audit command of decision 12.
   - Requirement rows and system properties, the other two reported
     families, are accepted in principle as the same mechanism with different
     cutters, and deferred (confirmed).

12. **Per-clause audit from the evidence is a requirement. STATED by Adam; to be added to the design.**
   - Whatever form per-clause results take, there must be a mechanism to
     audit the integrity of each clause from the evidence bundles.
   - On success: a way to extract evidence that the clause matches and is
     derived from a blessed specification.
   - On failure: a pointer to the evidence that shows the failure.
   - Status (assessed in the walk-through): the material exists, the mechanism does
     not. Archived under signatures today: the judged bytes, the goldens an
     appraisal used (inside its archived request, bound by the signed
     `input:evidence` digest), and the bids linking appraisal, judged
     measurement, references and blessings. Missing: the clause cutter as a
     shared library; an audit verb that walks the chain and extracts both
     sides of a clause; a structured refusal carrying clause names and
     evidence locators; the region-level in-sync comparison that completes
     "derived from a blessed specification".

13. **`{c}` in commands and judgments; one run per component (gap 8). DECIDED.**
   - `{c}` may appear in tool commands and in judgments, as it does in
     artifact ids: `verus.verify/{c}`, `VerusVerified/{c}`. Templates are
     blessed per release; instances are checked, not blessed.
   - A per-component judgment is one run per component, not one run over
     the workspace: an edit to one thread re-runs that thread's judgment only.
   - A family says what it covers by naming the kind it is one per
     (`one-per: <Kind>`; the field name is a placeholder). It is
     instantiated once for each instance of that kind the instance file
     lists; `{c}` takes the instance's name. A family with no `one-per` is a
     single judgment for the project (`ModelWellFormed`).
   - No conditions on components and no attribute vocabulary. A difference
     that matters to judgments is a difference of kind: Rust and C
     component code are separate kinds (placeholders `RustImpl`, `CImpl`),
     so `VerusVerified/{c}` is one per Rust implementation and is never
     instantiated for a C-only component.
   - Isolette facts behind this: every component has a C file (`_user.c`);
     eleven also have a Rust crate with `_app.rs`; seven have GUMBO
     contracts per HAMR's attestation report.
   - **TO ASK JOHN in the reply** (not yet understood on our side): how C and Rust component files are treated differently in the
     HAMR workflow. What each is for in a Rust component (is the C file glue
     or application code?); which judgments apply to C-only components;
     whether C files carry woven or generated regions; what the right kind
     names are, since his inventory already names these artifacts.

14. **A human sign-off is a blessing under the reviewer's key (gap 9). CONFIRMED.**
   - As the mapping document §2.4 already says: a reviewer blesses a
     measurement of the reviewed bytes under their own key; that chain's
     head is the current sign-off, and a later refusal means the subject
     changed since. It records which bytes were signed off, never why.
   - In the ontology: a reviewer party, and the reviewed artifact declared
     `established: blessed, by: reviewer`; the judgment
     (`ExternalBodyJustified/{c}`) anchors it. This is the one case where
     developer-side content has a blessed chain (compare decision 6).

15. **An omitted component is caught by derivation and enumeration (§8.6 Q5, last part). CONFIRMED.**
   - The instance file is anchored like any generated file, so a later edit
     is refused.
   - The conformance tool derives the instance data again from the promote's
     archived reports and compares. The codegen report and the attestation
     report are therefore archived as `bytes`, not hashed.
   - `Complete` checks every judgment family against every instance of the
     kind it is one per, reading the lists from the promote head's archive,
     never from disk, and requires that promote to be in sync with the
     blessed model.
   - Stated premise, not checked: HAMR's reports list every component (and
     contract, and clause) of the model. That is trust in the blessed tool.
     No second SysML reader is built to cross-check it.

16. **File lists stay explicit arguments and are audited; a promote is rerun when its audit fails. DECIDED 2026-12-22 (after the reply).**
   - The problem (design doc §11, docs/17 §7 item 12): a code-generation
     run's protocol must list the files to record, and that list is only
     known from the report the run writes.
   - Adam's strategy: (1) the instance file is measured once, in the promote;
     (2) each file-set protocol is concretized with explicit path arguments
     derived from the instance file, as today; (3) the conformance tool
     audits afterwards that the arguments the CVM recorded are consistent
     with the instance file measured in (1). This is the argument half of
     decision 5; no new ASP, no change to how requests are built.
   - The instance file on disk need not be trusted or re-measured: if it is
     altered before the concretizer reads it, the arguments disagree with
     the signed copy.
   - For the promote: it is concretized from the previous instance file; if
     the audit against the instance file that same run recorded fails, the
     run is nonconforming, is not the reference, and the pipeline
     concretizes again and reruns. The final run has one signature over
     inputs, code generation and outputs. No condition special to the
     promote: a stale list is a failed conformance check.
   - Not adopted: two separate runs; file-set ASPs reading their list from
     disk at measurement time; the list re-used as initial evidence (kept in
     mind as later hardening: it prevents where this detects).

## Questions to put to John in the reply

- **C and Rust component files** (from decision 13): how they are treated
  differently in the HAMR workflow; the role of the C file in a Rust
  component; which judgments apply to C-only components; whether C files
  have generated regions; the right names for the kinds.
- **Naming the two halves of `CodegenInSync`** (from decision 4): ours and
  `GenCodeAnchored` already do; the formalization's is their conjunction.

## Found while rewriting the drafts (step 1 of the update, 2026-12-22)

- **Correction to docs/19, gap 8, as pushed.** It says "every component has a
  C file, eleven also have a Rust crate, and seven have GUMBO contracts". By
  the codegen report the isolette has eleven model components; NINE have a
  Rust implementation and two are C only; seven have contracts. The count of
  eleven took two runtime-monitor crates for components. To fix in the
  planning repository on Adam's word.
- **A promote's arguments depend on its own output.** The files a
  code-generation run must record are known only from the report it writes,
  and the instance file is derived after it. Three ways out are listed in
  `artifact_ontology.md` §11; not decided. This is docs/17 §7 item 12.
- **A contract can reach into another file.** Three isolette contracts use
  definitions in `GUMBO_Library.sysml`, by the attestation report. A
  `CompContracts` view may need several parents (John's gap 3).
- **Short names.** In the isolette a component's own name is unique but
  terse (`ma`, `oit`), and the crate name is the whole instance path, so it
  cannot be derived from the short name as decision 4 assumed. The instance
  file carries both.
- **Thirty files no kind covers**: `logging.rs`, component `mod.rs`, the
  manifests of shared crates. Listed under `uncovered` in the instance file.
- **Whether `bless-model` requires the model to type-check** was in the old
  workflow draft and was not revisited when the promote lost its gates.

Further questions for John that follow: are short names unique in general;
is a contract's use of the GUMBO library part of the contract for alignment.

## Step 2 of the update, as built (2026-12-22)

- `cvm-ledger promote <protocol-dir>`: measure, appraise, and advance the
  reference if and only if every command exited cleanly and the nonces and
  signature held. Anchoring is reported and not required. The blessing's
  `rests_on` names the appraisal. `bless` refuses a promote's run that has no
  such appraisal, so `provision` no longer works on a promote.
- `cvm-ledger in-sync <promote chain>`: `CodegenInSync` as a comparison of
  stored packages, printed, exit 0 when every input the reference run read is
  the currently blessed one. Added because a reference cannot be re-appraised
  against itself. Not yet a ledger record.
- The promote records HAMR's two reports as bytes. The anchoring judgment no
  longer measures them: about 2 MB of evidence and golden exhausts the
  evidence tools' default heap, and with `CML_HEAP_SIZE=4096
  CML_STACK_SIZE=2048` one appraisal takes about 90 s.
- The isolette scenes run the promote before the model is blessed, show a
  failed HAMR run not advancing, and show `in-sync` turning true when the
  administrator blesses afterwards, with no second run.
- Not in step 2: the audit of a promote's arguments against the instance
  file (decision 16) and the instance file itself; both need the tools of
  step 4. The pipeline party is a note on the blessing, not a key.

## Step 4 of the update, as built (2026-12-22); step 3 folded in

- **`cvm_ledger/spec.py`**: reads `examples/hamr/` (artifacts, protocols,
  judgments, the stack file) and an instance file. Kinds with `recorded`
  (step 3), views, the kind-decides id grammar, command and judgment
  families. The per-project `artifacts.yaml`, `cvm_ledger/ontology.py` and
  `make_protocols.py` are gone.
- **`examples/hamr/tools/derive_instance.py`** (T1): the instance file from
  the layout and HAMR's two reports; `--layout-only` before any code
  generation; `--check` compares a fresh derivation with a file.
- **`cvm_ledger/plan.py`, `cvm-ledger concretize`** (T2): one plan per chain
  from the templates and the instance file, serialized as a protocol
  directory. Its output for `judge/ModelWellFormed` equals the hand-written
  generator's, byte for byte in args, session and manifest.
- **`cvm_ledger/conformance.py`, `cvm-ledger conforms`** (C): a protocol
  directory, or a stored run's archived term, session and manifest, against
  the plan. Shape and arguments, as decision 5 and decision 16 say. The
  instance file used is the one a code-generation run recorded: that run's
  own for the promote, the reference run's for everything else.
- **The verdict**: `protocol` is now `conforms | differs | unchecked`, the
  conformance tool's statement, with its differences and the bundle whose
  instance file it used. It is not derived from CVM components. `passed` =
  every component held and the protocol conforms. The `input:*` digests are
  judged against the run's own archive and are class `integrity`. No
  judgment protocol has a blessed chain (decision 3).
- **`stack`** is judged against `bless/Primitive/…` chains, one per binary.
  Verified on this machine: the CVM's `self` and `asp:<id>` slots equal a
  plain SHA-256 of the binaries, so `hashfile` over them makes the heads.
- **`promote`** advances on a clean exit AND a conforming run; `--check
  <command>` is the release's own test before the reference moves.
- **Decision 16 in practice**: the first promote of a project cannot conform
  (its protocol lists no generated file); the pipeline derives the instance
  file from that run's reports, concretizes again and reruns. The same
  happens whenever the architecture changes. Tested with a synthetic CVM
  and run on the isolette.
- **A measurement archives** the specification files and the root bindings
  it was concretized with, as one JSON blob, in place of the per-project
  file.

Departures and limits, for Adam to know:

- **The derive tool runs outside the CVM**, not as a command inside the
  promote as the step 1 draft had it (`ledger.derive-instance` is removed
  from `artifacts.yaml`; `Instance` is written by `hamr.codegen`). No ASP
  runs an arbitrary command. So "the recorded instance file is what this
  run's reports give" is checked on the host by `promote --check`, and is
  not yet repeatable from the bundle alone, although both reports are in it.
- **Views are left out of plans.** A judgment whose targets are views
  (`GumboVerusConsistent`) has `protocol: null`; `VerusVerified` too, since
  there is no Verus run here.
- **The term templates measure each target once**; the "again after the
  commands" part needs a term to carry a target twice.
- **`workflow.yaml` is read by nothing.**

## Step 5 of the update, as built (2026-12-22)

- **asp-libs, branch `feature/region-appraisers`** (off `ledger-asps`), one
  new package `executables/region_appr`: the cutter (`src/lib.rs`, five unit
  tests) and three binaries. `marker_regions_appr` and `gumbo_region_appr`
  are the companions of decisions 7 and 10; `region_cut` prints what they
  compare (`markers <file>`, `gumbo <file> <part-def>`, `--against <ref>`),
  for the audit of decision 12. Evidence = the current file's bytes; golden
  = the reference copy's bytes; `part_def` names the contract.
- **Clause detail (decision 11)**: clauses are cut by content on both sides
  and a refusal is one JSON object naming regions and clauses, with
  `outside_clause` for a difference in no named clause, and `missing` /
  `added` for regions and clauses. `cvm-ledger` prints it as a line.
- **`hashfile_many_appr`** returns a negative verdict on a golden it cannot
  read, where it used to fail the run; the ledger's per-companion
  missing-golden table is removed.
- **cvm-ledger**: a view is measurable when its region rule has a companion;
  it is planned as its parent file read whole under the rule's id, with
  `view_of` and the rule's arguments; its golden is its own slot in the
  promote (a generated view) or the reference of the file it names (any
  other). The promote records, whole, each file HAMR weaves into.
- **`GumboVerusConsistent/{c}`** has a protocol: seven instances on the
  isolette. Scene 7 shows the four cases on the real CVM.
- Departures: the cutter finds clauses in the files, not from HAMR's
  attestation report (the report's list is in the instance file for
  consumers). A reference with no region is a refusal. A file that is both
  recorded and a view's parent is read twice, not once. The third condition
  of the alignment judgment (decision 10's note) is not computed. The
  companions' own digests are not in the `stack` check.
- Adam's uncommitted asp-libs work (`hashfile_many`'s `exclude`, the `.bak`
  key) is untouched and uncommitted on the new branch.

## Step 6 of the update, as built (2026-12-22)

- **`cvm-ledger audit <appraisal-bid>`** (`cvm_ledger/audit.py`), decision
  12. Reads the ledger only. Per target: the judged slot and the reference
  slot with digests; the chain the reference belongs to and the blessing
  behind it (date, key fingerprint, note, and for a promote the appraisal it
  rests on); a check that the golden in the appraisal's archived request is
  that reference slot; for a file set, the paths that differ; for a view,
  every region and clause on both sides, and whether cutting again agrees
  with the record. `--target`, `--clause` (the clause as each copy has it),
  `--out DIR` (both copies as files), `--json`. Exit 0 when the evidence
  holds for every audited target.
- **The cutter is shared**, as decision 12 asked: `audit` runs asp-libs'
  `region_cut`, built from the same library as the two companions. Each
  region rule of `protocols.yaml` names its `cut` mode.
- **The middle link of "derives from a blessed specification"** is computed
  here: for a view of a blessed file, whether each code-generation run the
  appraisal relies on read that same region (the third condition of the
  alignment judgment). It is a finding of the audit, not a field of any
  verdict; recording it is `Complete`'s job (step 7).
- Scene 8 of the isolette runs the audit on a passing alignment, a weakened
  contract clause and a hand edit inside a marker region.

## Not yet decided

Nothing from John's document. The walk-through covered §8.6 Q1–Q5 and gaps
1, 2, 5, 8, 9, 10, 11 and the identifiers. Not walked through, by his own
marking: gaps 3 and 4 (the overlay, or now covered by views as targets),
6 (deferred), 7 (confirmed reading), 12 (a hand-written protocol).

Set aside by Adam for later, outside this reply:
- confirmation that promote heads are advanced by a pipeline party with its
  own key (proposed, not contradicted);
- confidentiality of whole application source in a replicated ledger;
- whether `CompTests`, `Scaffold`, `Schedule` differ from developer code.
