# The artifact ontology

DRAFT, revised 2026-12-22. This version follows the decisions taken on
`hamr-assurance-planning` docs/18 and answered in its docs/19; the record of
those decisions is [doc18_reply_notes.md](doc18_reply_notes.md). The drafts it
describes are `examples/hamr/` (the specification of a HAMR release) and
`examples/isolette/instance.yaml` (one project). §10 says what of this is
built: most of it is not, and part of what is built follows the earlier
version of this document and is replaced here.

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

- **Nobody approves it.** It is derived by a tool, `ledger.derive-instance`,
  and is itself an artifact (`Instance`, generated), anchored to the run that
  derived it, so a later edit to it is refused.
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

**Clause detail.** A contract is a component's whole GUMBO block; a clause is
one named assumption, guarantee or case inside it. A judgment is per
component and covers the whole contract. The companion also cuts at clause
names, found by content on both sides, and a refusal names the clauses that
differ, in a structured form, and flags a difference outside any clause. The
clause *names* come from HAMR's attestation report through the instance
file; the comparison is ours and is a comparison of bytes. A short clause
list cannot cause a false pass, only an unlabelled difference.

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
signature, the run's own request), *result* (a command's exit), *anchoring*
(a target against its reference), *recorded*, and the run's own
configuration. The record reads them apart:

| Field | Values | Meaning |
|---|---|---|
| `passed` | true, false | every component held |
| `result` | `clean`, `failed`, `none` | the commands' own verdicts |
| `anchored` | true, false | every target, and every view's region, matched its reference |
| `protocol` | to be settled | whether the run's protocol conforms to its blessed template; from the conformance tool, not from a comparison with a blessed run |
| `stack` | `blessed`, `unblessed`, `changed` | the CVM's and the ASPs' digests against the blessed primitives |

A run is *accepted* when its integrity, results and anchoring held, and
*passed* when everything did. A developer acts on the first; `--strict`, a
release and `Complete` on the second.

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

**Per-clause audit.** From the bundles it must be possible, for any clause,
to extract the evidence that it matches and derives from a blessed
specification, and on a failure to follow a pointer to the evidence that
shows it. Archived under signatures today: the judged bytes; the expected
values an appraisal used, inside its archived request and bound by a digest
under the appraisal's signature; and the identifiers linking an appraisal to
what it judged, to each reference and to the blessings behind them. To add:
the clause cutter as one library shared by the companion and the audit; an
audit command that walks the chain and shows both sides of a clause; a
refusal that carries clause names and evidence locators; and the comparison
between the reference run's copy of the model and the blessed copy, at
clause granularity.

## 10. What is built

On the branch `feature/ontology-appraisal`, tested and run end to end on the
isolette with the real CVM:

- appraisal through a per-project `artifacts.yaml`, each target's expected
  value read from the chain its artifact names;
- the verdict read apart into `result`, `anchored`, `protocol` and `stack`;
- recording ids, and the guard that confines them;
- `promote`: a command that writes is run, appraised and advanced if and only
  if it exited cleanly, the blessing naming the appraisal it rests on; `bless`
  refuses a promote's run otherwise. Not gated on blessed inputs;
- `in-sync`: the comparison of what a reference run read with the blessed
  inputs, printed and not yet recorded;
- HAMR's two reports recorded as bytes by the promote;
- a measurement archiving the declarations it ran under.

What these decisions replace in it:

| Built | Replaced by |
|---|---|
| one per-project file with kinds, components and locations | the specification and the instance file (§2) |
| the protocol author blesses a measurement of each judgment protocol; `protocol` compares a run with that blessed run | one acceptance per family; conformance to the template, checked by a tool (§6) |
| developer code declared blessed | recorded (§3.1) |
| the woven regions as a view of a hashed file | the file as bytes, judged by a region-aware companion (§5) |
| targets are measured artifacts only | views allowed (§3.4) |
| `{c}` over one hand-written list, in artifact ids only | families one per kind, over the instance file's lists (§3.4) |

Not built: the tools of §6, the region-aware companions, offline judgments
including `Complete`, the audit command, the stack's own chains, per-party
keys. `examples/isolette/artifacts.yaml` and `make_protocols.py` are what the
running example still reads; they follow the earlier design.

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
  attestation report. A `CompContracts` view may need several parents.
- **Short names.** A component's id is the thread's own name. In the isolette
  these are unique and terse (`ma`, `oit`); the crate name is the whole
  instance path and cannot be derived from the short name. Whether short
  names are unique in general is a question for the HAMR side.
- **Rust and C component code**: what each is for, which judgments apply to
  C-only components, and the right names for the kinds.
- **Files no kind covers.** The isolette's instance file lists thirty files
  HAMR writes once that the specification does not place: `logging.rs`, the
  component `mod.rs`, the manifests of shared crates.
- **Values of the verdict's `protocol` field** once it comes from the
  conformance tool, and where that tool's result is recorded.
- **Who blesses a release's specification**, and whether a pipeline party
  advances promotes.
- **Where region rules are defined.** They are named in `protocols.yaml` and
  implemented by companions; whether their definitions belong in the file.
- **Whether `bless-model` requires the model to type-check.**
- **Tests, scaffolding and schedules**: recorded provisionally.
- **Confidentiality** of whole application source in a replicated ledger.
- **Requirement rows and system properties** as further index sets: accepted
  in principle, deferred.
