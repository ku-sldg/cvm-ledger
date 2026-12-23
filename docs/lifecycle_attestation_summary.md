# Lifecycle attestation with cvm-ledger: executive summary

DRAFT, revised 2026-12-22 after the decisions recorded in
[doc18_reply_notes.md](doc18_reply_notes.md). The full design is
[artifact_ontology.md](artifact_ontology.md); the drafts are `examples/hamr/`
and `examples/isolette/instance.yaml`.

## The idea in one paragraph

A HAMR release comes with a specification: what kinds of artifact a HAMR
workflow produces, how each is measured, what claims are made about them,
and when those claims must hold. It is approved once per release. For a
given project a tool derives which concrete files instantiate those kinds,
protocols are filled in from that, run on the CVM, and their signed results
go to an append-only ledger. Every verdict is attributed to a declared
artifact, every expected value comes from a signed record, and nothing about
a project needs a strategy approval of its own.

## What is approved, and by whom

| Approved | When | By |
|---|---|---|
| the specification: kinds, protocol templates, judgment templates, workflow | once per HAMR release | the release's approver |
| the attestation stack: CVM, ASPs | once per stack release | the administrator |
| the model, the libraries, the tools | when they change | the administrator |
| a reviewed piece of content | at sign-off | the reviewer |
| a passing statement of "done" | at `certify` | the administrator |

Not approved by anyone: a project's instance file, any concrete protocol, a
code-generation run, developer code.

## The declarations

**The specification** (`examples/hamr/`), four files, naming no project.

- `artifacts.yaml`: kinds, each with a content class (`bytes`, `digest`,
  `digest-map`) and how it is established: `blessed` by a party, `generated`
  by a tool command, or `recorded`, which means measured and signed and
  judged against nothing. Views are regions of another kind's bytes. Tools
  are artifacts with command templates that read and write kinds.
- `protocols.yaml`: how each kind is measured and judged, and the term of
  each chain form. No project-specific arguments.
- `judgments.yaml`: one template per judgment family, with its claim, its
  targets and commands, and the premises it rests on. A family says which
  kind it is one per.
- `workflow.yaml`: the acts of the process and the judgments each requires.

**The instance file** (`examples/isolette/instance.yaml`), per project and
generated: the components, the instances of each kind, the values templates
leave open. The isolette has eleven components, nine with Rust code, seven
with contracts.

## How the pieces interact

- A tool derives the instance file from the project's layout and HAMR's
  reports. A second tool fills the templates' arguments from it. A third
  checks every resulting protocol against its template. Only the first and
  third are trusted.
- The CVM runs a protocol, signs the result, and records what it ran. It
  does not decide whether the protocol was an approved one; the conformance
  tool does, from the archived documents.
- How a target is judged follows from its declaration: a blessed artifact
  against its own chain; a generated one against the last clean run of the
  command that writes it; a recorded one against nothing; a view by reading
  its parent file whole and comparing only the view's region.
- One judgment reads expected values from many chains, and its record names
  each.

## End to end: the isolette code-generation pipeline

1. **Once per release.** The specification is blessed. The stack is blessed.
2. **Project setup.** The administrator blesses the model files, the
   libraries and the tool, one chain each.
3. **A model edit.** A developer changes `Regulate.sysml` and runs the
   well-formedness judgment. The type checker passes; the file is not the
   blessed one. The verdict says both, and nothing is blocked.
4. **Code generation, whenever wanted.** The pipeline runs HAMR under the
   CVM. The run records what it read and wrote, and becomes the reference
   for generated code if HAMR exited cleanly. It does not wait for the model
   to be blessed. The instance file is derived from the run's reports.
5. **Review.** The administrator blesses the model. If code generation
   already ran over those bytes, it is in sync with no second run. This is
   the only human approval the change needs.
6. **Implementation.** Developers write component code. It is recorded with
   every judgment that reads it and never blessed. The generated regions
   inside it stay anchored to the code-generation run, so a hand edit there
   is refused, naming the region and the clause.
7. **Judgments.** One run per component for each family that applies to it.
   An edit to one component's contract leaves its neighbours' results
   current, by re-appraisal.
8. **Done.** `Complete` checks every family against every instance, that the
   references are current and in sync, and that protocols conform. Its
   record lists what is open, who closes it, and every premise still
   informal. `certify` blesses a passing record.

## What exists and what does not

Exists, on the branch `feature/ontology-appraisal`, tested and run end to end
on the isolette with the real CVM: the specification as something tools
read; the derive tool; the concretizer; the conformance tool, whose result
is the verdict's `protocol`; appraisal with expected values from several
chains, the stack against its own blessed chains, and recorded kinds; a
promote that advances on a clean exit and a conforming run, ungated by
blessings; the offline in-sync comparison; views as judgment targets, with
two region-aware companions in asp-libs, so that the alignment judgment of a
component is about its contract and its woven code and names the clause
that differs; and an audit that walks from any verdict to the bytes on both
sides and the blessing behind the reference.

Does not exist: the verification family's protocol (no Verus run here); the
derive tool running inside the CVM; offline judgments including `Complete`;
command; per-party keys. The order of work is
in [doc18_reply_notes.md](doc18_reply_notes.md).
