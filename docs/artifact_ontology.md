# The artifact ontology

DRAFT, revised 2026-12-22. This version follows the decisions taken on
`hamr-assurance-planning` docs/18 and answered in its docs/19; the record of
those decisions is [doc18_reply_notes.md](doc18_reply_notes.md). The drafts it
describes are `examples/hamr/` (the specification of a HAMR release) and
`examples/isolette/instance.yaml` (one project). §10 says what of this is
built and what is not.

## 1. Why

An artifact used to exist only as a target-id string stamped on an ASP inside
some protocol directory. What it is, where it is, how it is observed, who
vouches for it and what it depends on were spread over directories and
prose. The ontology states those once, independently of any Copland protocol.

The earlier version stated them per project, and approved each generated
protocol directory. An auditor should instead approve *how* each category of
artifact is measured and *what* each family of judgments measures and runs,
once, and that approval should survive a change of architecture. So the
declarations are split: a **specification** of templates, blessed once per
HAMR release, and an **instance file** per project, which a tool derives and
nobody approves.

## 2. The pieces

| Piece | What it is | Changes when | Approved |
|---|---|---|---|
| `artifacts.yaml` | the kinds of artifact, the parties, the tools and their command templates | a HAMR release | once per release |
| `protocols.yaml` | protocol templates: how each kind is measured and judged, the term of each chain form | a HAMR or stack release | once per release, with the above |
| `judgments.yaml` | judgment templates, one per family | the assurance argument of a release | once per release, with the above |
| `workflow.yaml` | the acts of the process and the judgments each requires | the process of a release | once per release, with the above |
| instance file | a project's components, the instances of each kind, the values templates leave open | the architecture, the layout | by nobody: generated |
| concrete protocols | a template with its arguments filled | whenever either side changes | by nobody: checked for conformance |
| the ledger | signed measurements, appraisals, blessings | every act | it is the record |

The four specification files are blessed together, as one chain,
`bless/Specification`. Every installation of that HAMR release shares the
blessing. The party that gives it is not named yet.

## 3. The specification

### 3.1 Kinds

A kind is a class of artifact. An id is `Kind/instance.facet`. The kind
decides how the rest of an id is read: a kind whose instances are files takes
everything after the slash as the path (`SysModel/Regulate.sysml`); any other
kind takes `instance.facet` (`RustImpl/ma.woven`). Kinds are declared, so an
id is always parseable. A component's id is its short name; the crate name
and the model classifier are carried by the instance file, not derived.

| Field | Values | Meaning |
|---|---|---|
| `per` | `project`, `file`, `component`, `name` | what an instance is |
| `content` | `bytes` | the whole file, archived in the bundle |
| | `digest` | one file's hash |
| | `digest-map` | a set of files, one hash each; drift attributed per path |
| | `digest-map-composite` | one hash over a set, for a closure repaired as a unit; not implemented |
| `established` | `blessed` | a party vouches for the bytes; its reference is the head of `bless/<id>` |
| | `generated` | a tool command produces it; its reference is its slot in that command's reference run |
| | `recorded` | measured and signed, judged against nothing |
| `by` | a party, or `<tool>.<command>` | who or what establishes it |
| `at` | `<root>:<relpath>`, `{files: …}`, `{tree: …, suffix: …}` | where an instance is; `{file}`, `{c}`, `{crate}` are filled from the instance file |
| `instances` | a rule, in prose for now | how the instance file's list for this kind is derived |
| `view-of`, `region`, `anchor` | | a view: a region of another kind's bytes, the rule that cuts it, and what locates it |

**`recorded` is for what people write.** A component's application code,
its tests, its scaffolding and the schedule are measured and signed as inputs
of the judgments that read them, and judged by tests and proofs, never
against an approved copy. An ordinary edit refuses nothing and needs no
blessing. For tests, scaffolding and schedules this is provisional.

**A view is never measured by itself.** Its parent file is read whole, as
bytes, and a region-aware companion judges only the view's region (§5). A
view has its own `established`: the woven regions of an application file are
generated, inside a file that is recorded.

**A difference that matters to judgments is a difference of kind.** There are
no attributes on components and no conditions in judgments. Rust and C
component code are separate kinds (`RustImpl`, `CImpl`; the names are
placeholders until the HAMR side gives theirs), so a family that is one per
Rust implementation never has an instance for a C-only component.

### 3.2 Tools and commands

The tool named `t` is the artifact `Tool/t`, blessed like any other, and
every command of it reads that artifact. A command template says what runs
(`run`, `cwd`), what it reads and what it writes; `writes` must agree with
the `by` of the kinds it names. `one-per: <Kind>` makes a command a family:
one run for each instance of that kind, written `verus.verify/{c}`.

A command that writes has a reference chain, `promote/<tool>.<command>`.

### 3.3 Protocol templates

`protocols.yaml` is the mapping from abstract artifacts to the protocols that
measure them: the Copland term of each chain form, the ASP that realizes each
content class, the companion that judges it, and the CVM configuration that
follows. **A template carries no project-specific ASP argument.** This
mapping is part of what is blessed.

| Section | Says |
|---|---|
| `measure` | per content class: the measuring ASP, its companion, and its *recording id* |
| `regions` | per region rule: the id a view's parent is read under, the region-aware companion, what it cuts and how it refuses |
| `run` | per tool: the ASP that runs a command and the live companion that judges its exit |
| `terms` | per chain form: the order of measurements and runs |
| `targets` | per way an artifact is established: what it is measured under and judged against |

Every protocol is one `bseq both_paths` chain, signed once (`lseq` between
EXTEND/InNone ASPs fails the type check). A protocol that runs a command
measures its targets again after it.

**Recording ids.** A companion is bound to an ASP id, not to a target. A
second id that the manifest maps to the same binary carries the always-pass
companion; under it something is in the signed package and no verdict is
invented about it. Recording is confined to what is declared `recorded` and
to what a code-generation run itself writes.

### 3.4 Judgment templates

A judgment is a claim, the evidence for it, and the premises the evidence
rests on. One entry is one family, reviewed and blessed once with the
release. No instance of a family is blessed.

| Field | Meaning |
|---|---|
| `one-per` | the kind a family has one instance of. `{c}` takes the name of each instance of that kind in the instance file. Without it, one judgment for the project |
| `claim` | what a pass means |
| `evidence.targets` | the artifacts the judgment is about and measures. A view is allowed: one row per judgment, at the granularity of the claim. A tool that reads whole files keeps whole files |
| `evidence.commands` | tool runs, in order; each result is judged live |
| `evidence.requires` | the chains whose references the targets are judged against; checked, and written out because it is what must exist first |
| `evidence.protocol` | the template the judgment's protocol instantiates; `null` when there is none yet |
| `evidence.compare` | for an offline judgment: a statement over stored records, no CVM run |
| `premises` | keyed by id: what the evidence relies on and does not establish, or the interpretation placed on what it measures. `discharged-by` names the protocol component that establishes one, or `none` |

A narrow row is a promise about what the judgment depends on. It is part of
the template, so it is reviewed once.

### 3.5 Workflow

Acts, the party that performs each, and the judgments each `requires` or is
`advised` to run. The actor's own tool checks the requirements at the moment
of acting. The ledger performs nothing; it is read afterwards to audit. A
requirement may relax its reading: `anchored: false`, `conforming: false`.

## 4. The instance file

The project-specific half: the list of components, which concrete things
instantiate each kind and where, and the values a template leaves open
(`examples/isolette/instance.yaml`).

- **Nobody approves it.** It is derived by the release's derive tool
  (`examples/hamr/tools/derive_instance.py`), and is itself an artifact
  (`Instance`, generated): a code-generation run records it with what it
  generated, and a later edit to it is refused like an edit to any generated
  file.
- **It has two origins.** Known before any code generation: which model
  files exist, where the libraries and the tool are. That comes from the
  project's layout and must exist before the model can be blessed. Known only
  afterwards: the components, the generated files, the marker regions, the
  clauses. That comes from HAMR's codegen and attestation reports, which a
  code-generation run therefore archives as bytes.
- **It is kept as an intermediate artifact** that a later tool reads, not
  computed on demand and discarded.
- **What HAMR's reports give.** For the isolette: eleven components; for each
  whether it has a Rust implementation (nine do) and a GUMBO contract (seven
  do); the clauses of each contract by name and kind. The marker regions
  come from the application files.

## 5. How a target is judged

It follows from how the target's artifact is declared, not from the judgment.

| Declared | What is measured | Judged against |
|---|---|---|
| blessed | the artifact | the head of its own chain, `bless/<id>` |
| generated | the artifact | its slot in the reference run of `promote/<by>` |
| generated, in the run that writes it | the artifact, under a recording id | nothing: it is about to become the reference |
| recorded | the artifact, under a recording id | nothing |
| a view | its parent file, whole, as bytes | the parent's reference, on the view's region only |
| a command's result | the run | nothing; judged live on its exit |

**Region-aware companions.** For a view, the current file bytes are the
evidence and the reference copy of the same file is the expected value,
passed as the appraisal argument. The companion cuts the region from both,
with the same code in the same run, and compares only that. Everything
outside the region is ignored. A refusal names the region. So application
code is recorded *except* that its generated regions are anchored to the
code-generation run, in one measurement, and a judgment about one
component's contract is not disturbed by an edit to a neighbour's contract in
the same file.

Whose copy is the reference follows from the view's own declaration. A
generated view (`RustImpl.woven`) is recorded, whole file, by the promote
that writes it, under the view's id; that slot is its reference. Any other
view (`CompContracts`) takes the reference of the file it is cut from: the
measurement names that file in its arguments (`view_of`), and the blessed
copy of it is the golden. A reference that holds no such region, an
unblessed file or a first promote included, is a refusal, never a pass.

Two region rules are built (`asp-libs`, `executables/region_appr`):

| Rule | Cuts | Clauses start at |
|---|---|---|
| `hamr-markers` | the lines between `// BEGIN MARKER <name>` and `// END MARKER <name>`; a file has several regions | the comment that names one: `// assume X`, `// guarantee X`, `// case X` |
| `gumbo-block` | the `language "GUMBO" /*{ … }*/` block of the part definition the arguments name | a declaration: `assume X "…" :`, `guarantee X …`, `case X …`. A case's own `assume` and `guarantee` lines are its body |

**Clause detail.** A contract is a component's whole GUMBO block; a clause is
one named assumption, guarantee or case inside it. A judgment is per
component and covers the whole contract. The companion also cuts at clause
names, found by content on both sides, and a refusal names the clauses that
differ, in a structured form, and flags a difference outside any clause. The
comparison is ours and is a comparison of bytes. The clauses are found in
the files themselves, in the model and in the woven code under the same
names, so the cutter does not read HAMR's attestation report; the report's
clause list, carried by the instance file, is what a consumer uses to know
the full list. A short list cannot cause a false pass, only an unlabelled
difference. A refusal is one JSON object:
`{"mismatch": "regions", "regions": [{"region": …, "status": "differs" |
"missing" | "added", "clauses": {"case X": "differs"}, "outside_clause":
false}]}`.

**A chain with no reference.** Its targets get an expected value that cannot
match, in the form their companion reads, so the component fails and names
the artifact. Nothing is refused before the run except a target the
specification does not declare.

**Staleness.** A stored measurement can be re-appraised against a reference
that has moved, with no tool run. With a region-aware companion it passes
when the judgment's region is unchanged and fails when it changed.

**Each bundle carries the declarations it ran under**, so an appraisal on
another host or at a later time resolves through that copy.

## 6. The tools, and what each is trusted for

| Tool | Does | Trusted |
|---|---|---|
| derive | writes the instance file from the project's layout and HAMR's reports | yes, per release, or backed by a simpler validator: checking its derivation in full is the same computation as running it |
| concretize | fills a template's arguments from the instance file | no: its output is checked |
| conformance | checks every concrete protocol, compiled or written by hand, against its template | yes, per release |
| the CVM | runs a protocol, signs the result, and records what it ran | yes, as now |

**The CVM records; it does not check conformance.** A bundle carries, under
its signature, digests of the term, session and manifest it ran under. The
ledger archives those documents, and the digests tie the archive to the run.
The conformance tool reads the archived documents and the blessed template
and says whether the first is an instance of the second. It checks two
halves: the protocol's shape against the template (the term with its
arguments set aside, the ASPs and their order, the session, the manifest),
and its arguments against the instance file.

So "this run used an approved protocol" means it is an instance of the
blessed template. It does not mean it equals a blessed run of the same
instance, and no protocol instance is blessed.

## 7. Chains, and what a blessing is

| Chain | Reference | Moved by |
|---|---|---|
| `bless/<artifact>` | the blessed measurement of a blessed artifact | the artifact's party: the administrator; a reviewer for a sign-off |
| `promote/<tool>.<command>` | the last run of the command that exited cleanly | mechanically; proposed, a pipeline party with its own key |
| `bless/Specification` | the four specification files of a release | the release's approver, once |
| `bless/Stack` | the CVM, the ASPs and the evidence tools | the administrator |
| `bless/Certificate` | a passing `Complete` record | the administrator, by `certify` |

A judgment's runs are kept under `judge/<judgment>` and nothing there is
blessed.

**The promote is mechanical and is not gated.** A code-generation run
records what it read and what it wrote under one signature, and it becomes
the reference on one condition: the command exited cleanly. It is not gated
on its inputs matching blessed references, nor on `ModelWellFormed`; both
are still measured and reported. Two notions are thereby separate:

- *reference*: what code generation last produced. Generated code on disk is
  anchored to it, and it follows every clean run;
- *sanctioned*: that run's inputs were the blessed model, libraries and
  tool. Established afterwards by comparison (`CodegenInSync`), and an
  obligation of `Complete`.

Blessing may therefore follow code generation: if the administrator later
blesses the bytes a run already read, the comparison holds with no second
run. When the model changes, the administrator's blessing of the model is
the only human approval.

**A human sign-off** is a blessing, under the reviewer's key, of a
measurement of the reviewed bytes. The chain's head is the current sign-off;
a later refusal means the subject changed since.

## 8. The verdict

Every component of an appraisal has a class: *integrity* (the nonces, the
signature, and the digests of the run's own documents, which only tie the
archive to the run), *result* (a command's exit), *anchoring* (a target
against its reference), *stack* (the CVM's and an ASP's own digest against
the blessed primitive), and *recorded*. All are judged by the CVM. The
record reads them apart, and adds the one statement that is not the CVM's:

| Field | Values | Meaning |
|---|---|---|
| `result` | `clean`, `failed`, `none` | the commands' own verdicts |
| `anchored` | true, false | every target matched its reference |
| `stack` | `blessed`, `unblessed`, `changed` | every digest matched its primitive; the ones that did not have no blessed primitive; otherwise |
| `protocol` | `conforms`, `differs`, `unchecked` | the conformance tool's statement (§6), with the differences it found and the bundle whose recorded instance file it used. `unchecked`: no code-generation run has recorded an instance file yet |
| `passed` | true, false | every component held and the protocol conforms |

A run is *accepted* when its integrity, results and anchoring held, and
*passed* when everything did. A developer acts on the first; `--strict`, a
release and `Complete` on the second. A ledger that receives a record
derives every field again, the protocol's conformance included, from the
archived documents and the named instance file.

## 9. Done, and auditing it

**`Complete`** is a built-in offline judgment: does the ledger, now, close
the argument the release's templates lay out for this project? Its
obligations are derived from the specification and from the instance file
as archived by the reference run, never from disk:

| Obligation | Met when |
|---|---|
| `artifact-has-reference` | each blessed artifact has a head signed by its declared party; each generated one a slot in its reference run. None for a recorded artifact |
| `reference-run-is-clean` | each promote's reference rests on a clean result |
| `judgment-holds` | for every family and every instance of the kind it is one per, the latest appraisal passed |
| `evidence-current` | each appraisal is anchored to the current references, all from one snapshot |
| `protocol-conforms` | the conformance tool accepts each protocol relied on |
| `in-sync` | the reference run read the blessed inputs |
| `primitive-anchored` | every bundle's CVM and ASP digests match the blessed primitives |

Its record itemizes every obligation as met or open, with a specific reason
and the act and party that would close it, and lists every undischarged
premise. **`certify`** is the administrator blessing a passing record.

Enumerating families against instances is also how an omitted component is
caught, together with the conformance tool deriving the instance data again
from the archived reports. What is left is a premise: HAMR's reports list
every component, contract and clause of the model.

**Per-clause audit.** From the bundles alone it must be possible, for any
clause, to extract the evidence that it matches and derives from a blessed
specification, and on a failure to follow a pointer to the evidence that
shows it. `cvm-ledger audit <appraisal>` does this without running the CVM or
reading the working tree. For each judged target it gives:

- **the judged bytes**: the slot of the judged bundle, with its digest;
- **the reference bytes**: the slot of the reference bundle the record
  names, the chain it is the reference of, and the blessing behind it: when,
  under which key, with what note, and for a promote the appraisal it rests
  on;
- **that the two were what the CVM compared**: the golden inside the
  appraisal's archived request, which the appraisal's signature covers, is
  that reference slot;
- **for a view, every region and clause** on both sides, cut by the same
  cutter the companions use (`region_cut`), and whether cutting again agrees
  with the recorded verdict;
- **for a view of a blessed file, the link an appraisal cannot make**: did
  each code-generation run the same appraisal relies on read this same
  region? The woven code is the promote's, and the contract is the blessed
  one; this says the promote translated that contract.

`--clause` prints one clause as each stored copy has it, `--out` writes both
copies of each target as files, `--json` gives the whole audit to a program.
The exit code is 0 when the evidence holds for every audited target: the
record is consistent with it, nothing was refused, and each such link holds.

## 10. What is built

On the branch `feature/ontology-appraisal`, tested and run end to end on the
isolette with the real CVM:

- **the specification loader** (`cvm_ledger/spec.py`): kinds, tools and
  command templates, protocol templates, judgment templates, the stack's
  primitives; the kind-decides id grammar; the three ways a kind is
  established, `recorded` among them;
- **the derive tool** (`examples/hamr/tools/derive_instance.py`): the
  instance file from the project's layout and HAMR's two reports;
- **the concretizer** (`cvm_ledger/plan.py`, `cvm-ledger concretize`): a plan
  per chain, written as a protocol directory. It replaces the hand-written
  generator, and its output for the well-formedness judgment is identical to
  that generator's;
- **the conformance tool** (`cvm_ledger/conformance.py`, `cvm-ledger
  conforms`): a protocol directory, or the archived documents of a run,
  against the plan. The plan is the one computation shared with the
  concretizer; serializing it is the untrusted part, comparing with it the
  trusted one;
- **appraisal through the specification**: each target's expected value from
  the chain its kind names; the stack's digests against `bless/Primitive/…`
  chains; recorded kinds under recording ids; the verdict of §8, with
  `protocol` from the conformance tool;
- **`promote`**: advances when the command exited cleanly and the run
  conforms, the blessing naming the appraisal it rests on; `--check` runs
  the release's own test first. Not gated on blessed inputs;
- **`in-sync`**: the comparison of what a reference run read with the
  blessed inputs, printed and not yet recorded;
- **views as targets**: a view is measured as the file it is cut from, read
  whole under an id of its own, and judged by a region-aware companion
  against that file's reference (§5). The alignment family
  `GumboVerusConsistent/{c}` has a protocol, one instance per component with
  a contract; on the isolette, an edit to a neighbour's contract or to
  developer code leaves a component's judgment passing, and an edit to its
  own contract or inside a marker region is refused by clause;
- **`audit`** (`cvm_ledger/audit.py`): from an appraisal to both copies of
  every target and the blessing behind each reference, by region and clause
  for a view, with the check that the promote read the same contract (§9);
- a measurement archiving the specification and the root bindings it was
  concretized with, so that all of the above can be derived again anywhere.

What the tools do not do yet:

- **The derive tool runs outside the CVM.** No ASP runs an arbitrary
  command, so a promote records the instance file that is on disk, and
  "it is what this run's reports give" is asked by `promote --check`, on the
  host. An auditor cannot yet repeat that from the bundle alone, although the
  reports are in it.
- **The third condition of the alignment judgment is found by `audit`, not
  recorded.** An appraisal anchors the contract to the blessed model and the
  woven code to the promote. That the promote translated that same contract
  is computed by the audit from stored bytes. It is not in any verdict, so
  `--strict` does not see it; it belongs in `Complete`.
- **A file that is both recorded and a view's parent is read twice** when a
  judgment names both (`VerusVerified` would); they could share one read.
- **A protocol measures each target once**, not again after its commands.
- Offline judgments other than `in-sync`, including `Complete`; per-party
  keys.

## 11. Open

- **A protocol's arguments depend on a run's own output: decided.** The
  files a code-generation run must record are known only from the report
  that run writes. File lists stay explicit arguments, filled from the
  instance file, and the conformance tool audits the arguments the CVM
  recorded against the instance file measured in the promote. A promote is
  concretized from the previous instance file; if its arguments do not match
  the instance file that same run recorded, it is nonconforming, does not
  become the reference, and is rerun. Kept in mind as later hardening: the
  list passed to later protocols as initial evidence, which prevents where
  this detects.
- **Large artifacts as bytes.** The codegen report is about 700 KB. Recorded
  once by the promote it costs nothing noticeable. Anchored by bytes in a
  judgment, beside its golden, it exceeds the evidence tools' default CakeML
  heap, and with a larger heap one appraisal takes about 90 seconds. So the
  reports are recorded by the promote and not measured again. The region-aware
  comparisons are over files of tens of kilobytes and are unaffected, but the
  limit is close enough to matter for larger models.
- **A reference cannot be re-appraised.** The ledger refuses to judge a bundle
  against itself, and a promote's run that is the reference reads its
  configuration from its own chain. "Is the reference run in sync" is
  therefore the offline comparison, not a re-appraisal.
- **A contract can reach into another file.** In the isolette, the contracts
  of three components use definitions from `GUMBO_Library.sysml`, by the
  attestation report. The view is cut from the one file that holds the part
  definition; the instance file lists the others under `uses`, and nothing
  judges them for that component.
- **Short names.** A component's id is the thread's own name. In the isolette
  these are unique and terse (`ma`, `oit`); the crate name is the whole
  instance path and cannot be derived from the short name. Whether short
  names are unique in general is a question for the HAMR side.
- **Rust and C component code**: what each is for, which judgments apply to
  C-only components, and the right names for the kinds.
- **Files no kind covers.** The isolette's instance file lists thirty files
  HAMR writes once that the specification does not place: `logging.rs`, the
  component `mod.rs`, the manifests of shared crates.
- **Who blesses a release's specification**, and whether a pipeline party
  advances promotes.
- **Where region rules are defined.** They are named in `protocols.yaml` and
  implemented by companions in asp-libs; the file says in a comment what each
  cuts. Whether a rule's definition should be data the approver reads.
- **Companions are not in the stack check.** `stack` compares the binaries a
  measurement dispatched. A companion runs in the appraisal, and its digest
  is in the appraisal's own provenance, which nothing judges yet.
- **Whether `bless-model` requires the model to type-check.**
- **Tests, scaffolding and schedules**: recorded provisionally.
- **Confidentiality** of whole application source in a replicated ledger.
- **Requirement rows and system properties** as further index sets: accepted
  in principle, deferred.
