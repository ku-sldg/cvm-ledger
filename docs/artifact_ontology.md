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

**Protocols** are not declared anywhere: each is compiled, or hand-written and
checked, and has one chain named by its own id. Blessing a measurement of a
protocol is how the protocol itself is vouched for (§5b).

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

The binding from `content` to ASP and companion is the `observers` table of
`attestation-stack.yaml` (§3d), not part of the project's ontology. The ontology says what observation is wanted; the stack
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
| `evidence.compare` | for an offline judgment, a statement over ledger records with no CVM run and no protocol. Two forms so far: `left`/`right` as heads and slot names compared for equality (`CodegenInSync`); and `heads`/`appraisal`/`anchored-to`, which asks that named chain heads be signed by a party and that the latest `passed` appraisal of a judgment be anchored to exactly them (`ModelSanctioned`). Meta-policies of the form "version X signed by Y passes J" are this kind of judgment, not workflow rules |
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

## 3b2. Complete: what done means

`Complete` is a built-in offline judgment over the ledger, declared in
`judgments.yaml` so that it is blessed with the rest and so its premises are
listed. It asks whether the ledger, now, closes the argument the blessed
declarations lay out. Its obligations are derived by the tool from the
blessed files, one per (condition, subject) pair:

| Condition | One obligation per | Met when |
|---|---|---|
| `artifact-has-head` | declared artifact | a `bless/` head exists, or a slot at the producer's `promote/` head |
| `head-signed-by-declared-party` | head | the head's signer is the artifact's `by` |
| `judgment-holds` | judgment | the latest appraisal `passed`: result clean, anchored, protocol and stack as blessed; an offline judgment is evaluated in place |
| `evidence-current` | appraisal relied on | its `golden_provenance` names exactly the current heads, and every appraisal's heads come from one snapshot |
| `protocol-blessed` | appraisal relied on | its verdict reads `protocol: blessed`: the protocol's own chain has a head and the run's term, session and manifest matched it |
| `primitive-anchored` | bundle relied on | its prov `self` and `asp:*` slots match the primitives' heads (once primitives are declared) |

**The record is itemized, not a bit.** Like every appraisal it is a verdict
over components; here each component is an obligation with `status` (met or
open), a specific `reason` naming the head, bid or signer involved, the bids
it rests on when met, and a derived `repair`: the act in `workflow.yaml` and
the party that can close it, read from the artifact's `by` or the judgment's
protocol. The record names the snapshot of heads every obligation was
checked against, and lists every premise across all judgments whose
`discharged-by` is `none`, so a pass never hides what it rests on. Met
obligations are recorded too: on a pass the record is the whole argument by
bid; on a fail it is a work list per party. `cvm-ledger complete` prints the
open obligations grouped by party and exits by the verdict.

**`certify` is the act.** `Complete` holding means the ledger shows the
argument closes; nobody has vouched for anything by its being true, and it
can be false a minute later. `certify`, in `workflow.yaml`, is the
administrator blessing the latest passing `Complete` record as
`bless/Certificate`. The certificate is one signature from which the whole
argument hangs by bids, and it fixes the moment. CI checks `Complete` on
every run; a release needs `certify`.

**What this needs that the design did not have.** Primitives as blessed
artifacts, now `attestation-stack.yaml` (§3d); the delegation reading, that the administrator's
blessing of the ontology, which names the parties, authorizes the protocol
author's blessings; and per-party keys, without which every "signed by X"
above is a label.

## 3d. attestation-stack.yaml

The CVM, the ASPs and the evidence tools are artifacts too, but not the
project's: they are owned by the attestation team, change with a cvm-ledger
release rather than the architecture, are shared by every project on a host,
and are measured by a different mechanism. So they are declared in their own
file, `attestation-stack.yaml`, with the same schema, which `artifacts.yaml`
names in its `stack` field and never duplicates. Its chain is `bless/Stack`,
by the administrator; a stack upgrade re-blesses it and nothing in the
project.

| Field | Meaning |
|---|---|
| `roots` | `cvm`, `asp_bin`, `evidence_tools`, bound on the host like the project's roots |
| kind `Primitive` | `content: digest`, blessed by the administrator |
| `measured-by` | `prov.self` or `prov.asp`: the prov slot of every bundle this artifact's golden is compared to. A primitive is never a target in a term; the `prov` wrapper digests the running CVM and each dispatched ASP binary itself (SHA-256 over the file, `digest_self` and `digest_fs_location` in the CVM), and `hashfile` over the same path yields the same value, which is how the `bless/` head is made |
| `observers` | the content-class binding: which primitive realizes each observation and which judges it, and under `recorded` the recording id for each: the same binary under the always-pass companion, for a promote's own outputs (§5). Stack knowledge, so it lives with the primitives; the compiler reads it instead of hard-coding the table in §4 |

**What it grounds.** The `primitive-anchored` obligation of `Complete`:
every bundle relied on has `self` equal to the `Primitive/cvm` head and each
`asp:<id>` equal to its `Primitive/asp.<id>` head, and the ASPs used are the
ones `observers` names. That is the clause "attestation primitives blessed"
of the done argument.

**What it cannot say.** `self` is the CVM reporting its own digest. Anchoring
it says the running CVM reports the approved digest; a CVM that misreported
itself would not be caught. That is the trust root of a software-only stack,
and it is listed as a premise of `Complete` rather than claimed.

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
| requirement `protocol-blessed` | the run used the protocol as its author blessed it (§5b) (default true); `false` waives it, as a developer's act does |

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
| `promote/<tool>.<command>` | a command with `writes` | the tool artifact, the command's reads, the command, its writes. The writes are measured under *recording ids*, the same binaries with the always-pass companion (§5): signed, and judged against nothing, since the head they would be compared with is the one they are about to replace | the administrator, only when the inputs are anchored and the result slot is clean |
| `judge/<judgment>` | a judgment with `targets` | the targets, then the commands in order, then the targets again | the protocol author; the head supplies configuration goldens only, never a target's (§5b) |
| `bless/Ontology` | `artifacts.yaml`, `judgments.yaml`, `workflow.yaml` | their bytes | the administrator |
| `bless/Stack` | `attestation-stack.yaml` | its bytes | the administrator |
| `bless/Certificate` | the latest passing `Complete` record | the record's bytes | the administrator, by `certify` |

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
digests of the request documents archived with the head of the protocol's
own chain: the blessed measurement of that same protocol. A `judge/` chain's
head supplies these and nothing else; its target slots are never goldens.
With no head, the configuration goldens are missing and those components
fail, like any target without a head (§5b). The `asp:*` and `self` prov
slots are the stack's primitives, declared in `attestation-stack.yaml`
(§3d), and resolve against the `Primitive/*` heads; until those chains exist
they come from the protocol's own head.

**Classes of component.** Every component of an appraisal is one of:
*integrity*, the nonces, the signature and the run's own request evidence;
*result*, a command's exit judged live; *anchoring*, a target against the
head of its chain; *protocol*, the run's term, session and manifest against
the head of the protocol's own chain; *stack*, the CVM's and each ASP
binary's digest against the same head; *recorded*, what a promote wrote,
under the always-pass companion. All are judged by the CVM.

**The verdict reads them apart.** Beside `passed`, which keeps its plain
meaning, every component held, the record carries:

| Field | Values | Meaning |
|---|---|---|
| `result` | `clean`, `failed`, `none` | the commands' own verdicts; `none` for a judgment that runs nothing |
| `anchored` | true, false | every target matched the head of its chain |
| `protocol` | `blessed`, `unblessed`, `changed` | the chain has a head and the three documents matched it; it has no head; it has one and a document differs |
| `stack` | `blessed`, `unblessed`, `changed` | the same for the binaries. Apart from `protocol` because a rebuilt ASP changes no protocol; when `attestation-stack.yaml` has chains of its own (§3d) this field compares against those |

A run is *accepted* when integrity, results and anchoring held: the claim
holds over sanctioned bytes. It *passed* when every class did. A developer
acts on the first; `--strict`, a release and `Complete` on the second.

**Recording ids.** A companion is bound to an ASP id, not to a target, so a
promote cannot judge its inputs and skip its outputs under one id. The
manifest maps a second id to the same binary (`record_hashfile` to
`hashfile`), and the session pairs that id with the always-pass companion.
The outputs are then in the signed package, ready to be goldens once the
promote is blessed, and no verdict is invented about them. An id that judges
nothing is confined: a measurement under an ontology is refused if a
promote's own output is not recorded, or if anything else is. A judgment
finds the promote head's slot by target id, whichever id measured it there.
How two promotes' outputs differ is a comparison of two stored packages.

**A chain with no head.** Its targets get a golden that cannot match, in the
form their companion reads (an empty map for a `digest-map`), so the
component fails and names the artifact, and the provenance lists it under
`missing` with its chain. Nothing is refused before the run except a target
the ontology does not declare.

**Which ontology.** A measurement archives the `artifacts.yaml` it ran under
(its protocol directory's `meta.json` names the file and gives the chain id).
An appraisal resolves through that archived copy, on any host and at any
later time, and carries the same reference.

`golden_provenance` in the appraisal record carries one entry per chain head
used, with the chain's id, and the configuration's reference first.

## 5b. Blessing a protocol

Reviewing a protocol is blessing a measurement of it. A measurement bundle
archives the exact term, session and manifest that ran, so a blessing of it
under the protocol author's key is a signed statement that this protocol, in
these bytes, is the evidence for its judgment. Later runs are judged against
that archive by the protocol components. No separate artifact or
measurement of the directory is needed: the ledger already archives what
ran, and already computes these goldens from the reference's documents.

**It is a fact in the record, not a gate.** `protocol` reads `blessed` when
the protocol's own chain has a head and the run's three documents matched
it; `unblessed` when there is no head, which tells the author there is
something to review; `changed` when a reviewed protocol was altered, with
the failing component naming the document. In the last two the result and
anchoring components are unaffected. Nothing is injected that could pass
trivially, and the CVM judges every component. Development never stalls: a
developer reads `result` and `anchored`. A run of an unblessed protocol can
never later pass for a blessed one, because the reading is derived from
components under the appraisal's own signature, and a merging ledger
derives it again.

**Enforcement is a policy, applied where it belongs.** `attest --strict`
makes the exit code follow `passed`, for CI; the `protocol-blessed`
qualifier on a requirement in `workflow.yaml` does the same for an act.
Same verb, same bundle, for the developer's desk and the release; only the
reading differs.

**Content enforces re-review.** A protocol that is recompiled after the
ontology or its judgment changes has a different term, so its runs read
`changed` until the author blesses a measurement of the new one. This
includes a protocol whose arguments carry a file list: when codegen adds a
file and the list is regenerated, the protocol measures something its author
never saw, and says so. The blessing's note records the ontology digest the
protocol was compiled from, so the chain is also the history of which
ontology each version answered to. Hand-written protocols are blessed the
same way; `bless` on a `judge/` chain runs the conformance check of §3b
first and refuses a protocol that does not meet its judgment's declaration,
since that blessing is the signature that should not exist.

**Sanction chains pin their own protocol.** On a `bless/` or `promote/`
chain the head is blessed by the artifact's party or the administrator, and
the same head supplies the configuration goldens, so that party's blessing
also vouches for the protocol that measured. Whether those protocols need
the protocol author's separate signature is open (§7).

**In cvm-ledger** (`cvm_ledger/ontology.py`, `appraise.py`): the resolver
takes configuration goldens from the protocol's own chain and target goldens
from the ontology's; failing components carry their class; the appraisal
record carries `result`, `anchored`, `protocol` and `stack`; `--strict`.
Nothing changes in `judgments.yaml`: `protocol: judge/ModelWellFormed` names
the chain whose head is the blessed protocol.

## 6. Invariants the compiler checks

1. Every target id in every compiled protocol is an artifact id declared here, and the same id compiles to the same measurement program everywhere.
2. Every chain is `bless/<artifact>`, `promote/<tool>.<command>`, `judge/<judgment>`, `bless/Ontology`, `bless/Stack` or `bless/Certificate`; nothing else is blessed.
3. `writes` and `by` agree: an artifact is written by exactly the command its `by` names, and a command writes exactly the artifacts that name it.
4. A view's `of` is a `bytes` artifact, or a `digest-map` artifact whose files are archived (open: §7).
5. No location is absolute.

## 7. Open

- `CompImpls/{c}.woven` is a generated region of a `digest-map` artifact, whose files are not archived, so the consumer cannot cut it from the bundle. Either `CompImpls` becomes `content: bytes` for the `_app.rs` file, or the woven block is a target of its own measured by `readfile_marker_range`.
- The region rules (`directive-comment`, `gumbo-block`, `hamr-woven-block`) are only named here. Whether their definitions belong in this file or in the consumer is undecided.
- `GenCode/rest` is defined by subtraction. HAMR's reporter knows the ownership of every file it writes and could emit the `GenCode`, `CompImpls`, `CompTests` and `Scaffold` entries directly.
- The planning repository's `Env.*` keys are here `Tool/hamr` (the jar's digest, not a version string) and `SysLib/hamr-aadl` (an input the model imports, not part of the tool). The `Env` category is gone: a tool is an artifact of kind `Tool`, and what a tool consumes is an input like any other. Compatibility with that repository's `artifacts.yaml`, `dependencies.yaml` and `judgements.yaml` is deferred.
- Whether the ledger's `protocol_id` becomes the chain id.
- Whether `bless/` and `promote/` protocols need the protocol author's signature in addition to the sanctioning party's, and if so how one chain carries two kinds of blessing.
- Whether `inputs-closed` (a command's behaviour depends only on its declared reads and tool) belongs on the command in `artifacts.yaml`, so judgments inherit the assumption instead of restating it.
- Whether `reviewed` on a judgment is a digest, or the reviewed term itself kept beside the file.
- Whether `requires` should be written or only reported, since a derivable field that must agree is one more thing to keep in sync.
- `compare` has two ad hoc forms; a small query language over records (chains, heads, signers, appraisals, provenance) would replace both once a third offline judgment appears.
- Which attesting place runs a judgment is a deployment fact; it is held for the workflow file.
- Gating. A judgment does not say who acts on it. Which promotes or blesses require which judgments is a workflow fact and belongs to a third file, workflow/gates, not yet drafted; a `requires: [<judgment>]` on a command in `artifacts.yaml` is the alternative if a third file is not wanted.
