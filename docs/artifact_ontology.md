# The artifact ontology

DRAFT, 2026-12-21. A project declares its artifacts once, independently of
any Copland protocol, in `artifacts.yaml`, and its claims about them in
`judgments.yaml`. cvm-ledger compiles protocols from the two and resolves every
appraisal golden through the first. The isolette drafts are
`examples/isolette/artifacts.yaml` and `examples/isolette/judgments.yaml`.

## 1. Why

Today an artifact exists only as a target-id string stamped on an ASP inside
some protocol directory. Its identity, its location, its measurement, who
may vouch for it and what it depends on are spread over protocol directories
and prose, and every protocol that reads the same eleven model files repeats
them. The question the multi-golden appraisal needs answered, "where does
the golden for this target come from", is a property of the artifact, not of
the protocol asking. The ontology is where that property lives.

## 2. Entities

Two kinds of entity in `artifacts.yaml`, parties, and judgments in their own file.

**Artifacts** are things with bytes, located and established. Their ids are
`<Kind>` or `<Kind>/<instance>`; the instance may be a path-like name, a
component name `{c}`, or a facet after a dot (`CompImpls/{c}.woven`).

**Tools** are programs the workflow runs. The tool named `t` *is* the artifact
`Tool/t`, one file or a `digest-map` over a closure, blessed like any other;
the `tools` entry adds its *commands*, each a way of invoking it that reads
artifacts and writes artifacts, or writes nothing and is pure judgment.

**Judgments** are claims about artifacts, with the evidence that supports
each and the premises the evidence rests on, each marked by what discharges it. They are written by a
different hand than the inventory and change at a different rate, so they
live in `judgments.yaml` (§3b) and refer to artifacts by id.

**Protocols** are artifacts too, of the built-in kind `Protocol`, instantiated
by the compiler rather than listed by the author (§5b).

**Parties** are the roles that bless: the administrator for specifications,
tools, promotes and the ontology itself; the developer for what HAMR leaves
to people; the protocol author for protocols. Keys come later (mapping §5.1
item 2).

## 3. Fields

### Top level

| Field | Meaning |
|---|---|
| `schema`, `project` | version of this format; the project's name, used in chain ids |
| `roots` | named roots; every location is `<root>:<relpath>`; the host binds non-project roots outside the file |
| `parties` | the blessing roles |
| `components` | the instances `{c}` ranges over; `{C}` and other fields are per-instance substitutions |
| `kinds` | defaults for the artifacts of a kind |
| `artifacts` | the artifacts |
| `tools` | the tools' commands |

### Kinds and artifacts

An artifact takes `content`, `established` and `by` from its kind and may
override them. An id containing `{c}` declares one artifact per component.

| Field | Values | Meaning |
|---|---|---|
| `content` | `bytes` | the whole file is archived in the bundle; views are cut from it later. Measured by `readfile`, judged by `goldenbytes_appr` |
| | `digest` | one file's hash. `hashfile`, `goldenbytes_appr` |
| | `digest-map` | a set of files, one hash each, drift attributed per path. `hashfile_many`, `hashfile_many_appr` |
| | `digest-map-composite` | one hash over a set of files: the SHA-256 of the canonical digest-map JSON (sorted root-relative paths) of the same locator. Equality only; no per-path attribution. Not yet implemented |
| | `view` | a region of another artifact's archived bytes; never measured, never a target |
| `established` | `blessed` | a party vouches for the bytes. Golden: the slot at the head of `bless/<id>` |
| | `generated` | a tool command produces it. Golden: its slot at the head of `promote/<tool.command>` |
| `by` | a party or `<tool>.<command>` | who or what establishes it; must agree with `established` |
| `at` | `<root>:<relpath>` | one file |
| | `{files: [...]}` | an explicit set |
| | `{tree: <root>:<relpath>, suffix?, except?}` | a walk; `except` lists artifact ids or locations removed from the walk |
| `of`, `region`, `anchor` | | a view: the parent artifact, the cutting rule's name, a content anchor. The rule is implemented by the consumer; the ontology only names it. A view has its own `established` |

A `digest-map-composite` is a pure function of the digest-map measurement of
the same files, so the ledger can derive one from any stored map, never the
reverse. Choose it by repair granularity, not by size: for an artifact that
is only ever repaired whole and whose per-path refusal nobody reads, a tool
closure such as a Rust toolchain, the composite is the honest observation
and keeps a megabyte of paths out of every appraisal term. Everything else is
a `digest-map`. An artifact has one content class, never both; the composite
is one map's hash, not a combination of several maps.

The binding from `content` to ASP and companion is a table in the compiler,
not in the ontology. The ontology says what observation is wanted; the stack
says how it is made.

### Tools

| Field | Meaning |
|---|---|
| `artifact` | the `Tool/…` artifact that is this tool; defaults to `Tool/<name>`. Every command reads it |
| `commands.<name>.run` | the argv, with locations as `<root>:<relpath>`; the first element is resolved on the host's PATH |
| `commands.<name>.reads` | artifacts and kinds read; a bare kind means all its instances |
| `commands.<name>.writes` | artifacts and kinds written; each must have `established: generated, by: <tool>.<name>`, and the compiler checks the two agree |
| `commands.<name>.cwd` | optional working directory, a location |

A command run produces a result slot `<tool>.<command>.result`, content
`result`, judged live by `run_command_*_appr` on the exit code. It is a slot of
the bundle, not an artifact: a run is an action, and no file holds it.

## 3b. judgments.yaml (structure under iteration)

A judgment is `claim`, `evidence`, `premises`. The evidence reads top to
bottom in the order a reviewer asks: what is measured, what must already be
blessed, what runs, how the answer is read, where the compiled protocol is.

| Field | Meaning |
|---|---|
| `claim` | what a pass means, in prose |
| `evidence.targets` | the artifacts measured in the judgment's run, each anchored against its chain head; artifacts only, never a run. The full dependency row, stated on purpose: with commands, the compiler refuses a list missing any command's reads or tool |
| `evidence.commands` | the tool runs, in order, if any; each result slot `<tool>.<command>.result` is judged live. Absent for an anchoring judgment |
| `evidence.requires` | the chain heads whose slots are the goldens; derivable from `targets` and `established`, so checked rather than trusted, and written out because it is what an installer must provision first |
| `evidence.protocol` | the protocol directory the compiler writes and `attest` invokes; `dir:` instead names a hand-written protocol; `null` declares a judgment with no protocol yet |
| `evidence.compare` | for an offline judgment, a statement over ledger records with no CVM run and no protocol. Two forms so far: `left`/`right` as heads and slot names compared for equality (`CodegenInSync`); and `heads`/`appraisal`/`anchored-to`, which asks that named chain heads be signed by a party and that the latest passing, authorized appraisal of a judgment be anchored to exactly them (`ModelSanctioned`). Meta-policies of the form "version X signed by Y passes J" are this kind of judgment, not workflow rules |
| `premises` | keyed by a short id, the premises under which the evidence supports the claim: facts about tools and environment, and the interpretation placed on what is measured, such as "exit 0 from tipe means well-formed." Each has `text` and `discharged-by`: a component of the protocol that establishes it (a target or result slot, which the checker verifies exists), or `none` while it is informal. A premise that can become a measurement should, and then stays listed as discharged, so the list is always the complete argument and a removed component visibly reverts its premise to `none` |
| (derived) | a judgment holds when the appraisal of its protocol's measurement passes; how each slot is judged follows from its content class. A verdict is attributed to every artifact in `targets` that is not a `Tool` |

**The declaration binds the protocol.** `targets`, `commands` and `requires`
are a specification, and a protocol is the judgment's evidence only if it
meets it. For a compiled protocol the compiler constructs the term from them,
so it meets them by construction. For a hand-written protocol (`dir:`) a
checker verifies conformance: the term's target set equals `targets`; it
contains, in order, one `run_command` ASP per entry of `commands` whose
arguments equal that command's `run` with roots resolved; and its goldens
resolve to the heads in `requires`. A protocol that fails the check is not
admitted, whatever its directory is called. With `protocol: null` the three
fields are the specification a future protocol must meet, and the judgment is
reported as declared without evidence rather than refused.

Written back by the compiler into `protocols/<id>/compiled.json`, never into
this file: the term's digest, the ASPs the manifest installs, the targets and
their golden sources, the ontology digest compiled from. Nothing flows back
into `judgments.yaml`: a protocol's review is a blessing in the ledger (§5b),
not a field.

What the compile rules guarantee for a passing judgment: the measured bytes
equal the sanctioned heads, the tool that ran is the blessed artifact, and the
verdict was computed in the same signed run. Everything else a pass is taken
to mean rests on a premise, and `premises` is where they are written down,
each with what discharges it.

## 3c. workflow.yaml

The acts of the process, who performs each, and which judgments must hold
first. The actor's own tool checks the preconditions at the moment of acting:
`cvm-ledger bless` for a blessing, CI for a build, a hook or the developer's
hand for an edit. The ledger is a store of records and performs nothing; it
is read afterwards to audit that an act's preconditions were met, since a
blessing record can name the appraisals it relied on.

| Field | Meaning |
|---|---|
| `acts.<name>.by` | the party that performs the act |
| `acts.<name>.does` | what the act is, in prose |
| `acts.<name>.requires` | judgments that must hold or the act is refused |
| `acts.<name>.advised` | judgments worth running; nothing refuses without them |
| requirement `anchored` | every target matched its chain head, and the head was blessed by the party `artifacts.yaml` names for that artifact (default true). This is where `by` becomes enforced rather than descriptive, and where per-party keys (mapping §5.1 item 2) bite |
| requirement `authorized` | the protocol that produced the evidence is blessed (§5b) (default true) |

The file speaks of current heads only. A specific version or signer never
appears in it: a policy that named bids would change every time a head
moved. Statements about particular versions are offline judgments
(`ModelSanctioned`) or audit queries (`appraise --against`).

## 4. What the compiler produces

Every protocol is one `bseq both_paths` chain, signed once (`lseq` between
EXTEND/InNone ASPs fails the type check). A protocol that runs a command
measures its targets again after it, so the bytes the tool read are the bytes
measured; this is a compile rule, not a per-judgment choice. Chain ids replace protocol ids as
the thing a blessing names.

| Chain | Compiled from | Term | Who blesses |
|---|---|---|---|
| `bless/<artifact>` | an artifact with `established: blessed` | its one measurement | the artifact's `by` |
| `promote/<tool>.<command>` | a command with `writes` | the tool artifact, the command's reads, the command, its writes | the administrator, only when the result slot is clean |
| `judge/<judgment>` | a judgment with `targets` | the targets, then the commands in order, then the targets again | nobody for its targets; the protocol itself is blessed as `Protocol/judge.<judgment>` (§5b) |
| `bless/Protocol/<id>` | every protocol directory, compiled or hand-written | the directory's term, args, session and manifest as `bytes` | the protocol author |
| `bless/Ontology` | `artifacts.yaml` and `judgments.yaml` | their bytes | the administrator |

Target ids in compiled terms are artifact ids. Session `ASP_Types` and
`ASP_Comps`, the manifest, and `asp_args.json` are derived; the protocol
directory becomes a compiler output that may be cached but is never edited.

**How the arguments are populated.** For every target the compiler looks up
the artifact; its content class picks the ASP and its companion, its `at`
fills the arguments, and the roots bind the paths. Nothing in `judgments.yaml`
contributes a value.

| Content | ASP, companion | Arguments from the declaration |
|---|---|---|
| `bytes` | `readfile`, `goldenbytes_appr` | `filepath` = the resolved `at` |
| `digest` | `hashfile`, `goldenbytes_appr` | `filepath` = the resolved `at` |
| `digest-map` | `hashfile_many`, `hashfile_many_appr` | `root` = the resolved root; `files` from `files`, or `walk_dirs` and `walk_suffix` from `tree` and `suffix`; `exclude` = `except` expanded to paths |
| the command (result slot) | `run_command_<tool>`, its `_appr` | `exe_args` = the command's `run` with every `<root>:<relpath>` resolved; `cwd` if the command has one |

The manifest's ASP list is the set of ASPs used; the session's types and
companions follow from the content classes; the target ids are the artifact
ids. The root bindings are the one input the two files do not hold: they come
from the host, a `roots.local.yaml` or environment variables, read at compile
time and recorded in `compiled.json`. Resolving them at compile time puts
absolute paths into the blessed term, so a protocol compiled on one host is
not the protocol on another (mapping §5.1 item 4). The fix is for the ASPs to
accept `<root>:<relpath>` and resolve roots at run time, which keeps the
bindings out of the signature; until that lands in asp-libs the compiler
resolves.

A judgment that seems to need an argument of its own, `tipe --exclude …`,
needs a second command in `artifacts.yaml` with its own `run` and result
artifact: arguments change what was run, so they belong with the declaration
of what runs. Pinning a target to a specific head for a historical
re-appraisal is an `attest --against` flag, not a declaration.

## 5. Golden resolution

For an appraisal of a bundle of chain `X`, each judged target `T` gets its golden by `T`'s `established`:

- `blessed`: the slot `T` at the head of `bless/T`.
- `generated`: the slot `T` at the head of `promote/<by>`.
- the command's result slot: no golden; the live companion judges it.

Configuration goldens (`input:manifest`, `input:session`, `input:term`) are
digests of the documents of the protocol that ran. Their reference is the
protocol's own chain, `bless/Protocol/<id>`, when it has a head; otherwise
the directory on disk, and the appraisal is then unauthorized (§5b). A
protocol's chain supplies configuration goldens only, never a target's. The `asp:*` and
`self` prov slots are the attestation stack's own tools, `Tool/cvm` and
`Tool/asp.readfile` and so on, and resolve the same way once declared; until
then they come from the ontology head's package.

`golden_provenance` in the appraisal record carries one entry per chain head
used. A target with no covering head fails closed, as today.

## 5b. Protocol authorization

Reviewing a protocol is blessing it. Every protocol directory, compiled or
hand-written, is an artifact `Protocol/<id>` whose content is its documents,
and `bless/Protocol/<id>` under the protocol author's key is a signed bundle
saying "this party vouches for this protocol as the evidence for its
judgment." A digest noted in a YAML file would be a remark; the blessing is
evidence, in the same ledger and under the same mechanism as every other
sanction. The example's `provision gencode --note "pin the configuration"`
was a protocol blessing without the name.

**Authorization is a fact in the record, not a gate.** Every appraisal
records where its configuration goldens came from. From a `bless/Protocol/<id>`
head: the appraisal is *authorized*, and `golden_provenance` names the
blessing and its signer. From the compiled directory on disk, because no
head exists or the directory no longer matches it: the appraisal runs
normally and the record says `authorized: false`. Development never stalls,
and an unauthorized verdict can never later pass for an authorized one,
because the distinction is under the appraisal's own signature.

**Enforcement is a policy, applied where it belongs.** `attest
--require-authorized` for CI; a ledger-wide setting for a release ledger;
and the workflow file's gates, where "a promote is not blessed on an
unauthorized ModelWellFormed" will be written. Same verb, same bundle, for
the developer's desk and the release gate; only the policy differs.

**Content enforces re-review.** The compiler re-emits a protocol when the
ontology or its judgment changes; the new directory has new bytes, the head
no longer matches, and every appraisal under it is unauthorized until the
author blesses again. The blessing's note records the ontology digest the
protocol was compiled from, so the chain is also the history of which
ontology each version answered to. Hand-written protocols are blessed the
same way; `bless` runs the conformance check of §3b first and refuses a
protocol that does not meet its judgment's declaration, since that blessing
is exactly the signature that should not exist.

**What this needs in cvm-ledger.** `bless` accepting a protocol directory
as its subject; the appraisal record carrying `authorized` and the
configuration source; `--require-authorized`; and `Protocol/<id>` and
`Ontology` as built-in kinds the compiler instantiates. Nothing changes in
`judgments.yaml`: `protocol: judge/ModelWellFormed` already names the
artifact whose chain carries the authorization.

## 6. Invariants the compiler checks

1. Every target id in every compiled protocol is an artifact id declared here, and the same id compiles to the same measurement program everywhere.
2. Every chain is `bless/<artifact>`, `promote/<tool>.<command>`, `bless/Protocol/<id>` or `bless/Ontology`; nothing else is blessed.
3. `writes` and `by` agree: an artifact is written by exactly the command its `by` names, and a command writes exactly the artifacts that name it.
4. A view's `of` is a `bytes` artifact, or a `digest-map` artifact whose files are archived (open: §7).
5. No location is absolute.

## 7. Open

- `CompImpls/{c}.woven` is a generated region of a `digest-map` artifact, whose files are not archived, so the consumer cannot cut it from the bundle. Either `CompImpls` becomes `content: bytes` for the `_app.rs` file, or the woven block is a target of its own measured by `readfile_marker_range`.
- The region rules (`directive-comment`, `gumbo-block`, `hamr-woven-block`) are only named here. Whether their definitions belong in this file or in the consumer is undecided.
- `GenCode/rest` is defined by subtraction. HAMR's reporter knows the ownership of every file it writes and could emit the `GenCode`, `CompImpls`, `CompTests` and `Scaffold` entries directly.
- The planning repository's `Env.*` keys are here `Tool/hamr` (the jar's digest, not a version string) and `SysLib/hamr-aadl` (an input the model imports, not part of the tool). The `Env` category is gone: a tool is an artifact of kind `Tool`, and what a tool consumes is an input like any other. Compatibility with that repository's `artifacts.yaml`, `dependencies.yaml` and `judgements.yaml` is deferred.
- Whether the ledger's `protocol_id` becomes the chain id.
- Whether `inputs-closed` (a command's behaviour depends only on its declared reads and tool) belongs on the command in `artifacts.yaml`, so judgments inherit the assumption instead of restating it.
- Whether `reviewed` on a judgment is a digest, or the reviewed term itself kept beside the file.
- Whether `requires` should be written or only reported, since a derivable field that must agree is one more thing to keep in sync.
- `compare` has two ad hoc forms; a small query language over records (chains, heads, signers, appraisals, provenance) would replace both once a third offline judgment appears.
- Which attesting place runs a judgment is a deployment fact; it is held for the workflow file.
- Gating. A judgment does not say who acts on it. Which promotes or blesses require which judgments is a workflow fact and belongs to a third file, workflow/gates, not yet drafted; a `requires: [<judgment>]` on a command in `artifacts.yaml` is the alternative if a third file is not wanted.
