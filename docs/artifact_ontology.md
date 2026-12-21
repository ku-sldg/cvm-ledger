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
each and the assumptions the evidence rests on. They are written by a
different hand than the inventory and change at a different rate, so they
live in `judgments.yaml` (§3b) and refer to artifacts by id.

**Parties** are the roles that bless. Keys come later (mapping §5.1 item 2).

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

A judgment is `claim`, `evidence`, `assumptions`. The evidence reads top to
bottom in the order a reviewer asks: what is measured, what must already be
blessed, what runs, how the answer is read, where the compiled protocol is.

| Field | Meaning |
|---|---|
| `claim` | what a pass means, in prose |
| `evidence.targets` | the artifacts measured in the judgment's run, each anchored against its chain head; artifacts only, never a run. The full dependency row, stated on purpose: with commands, the compiler refuses a list missing any command's reads or tool |
| `evidence.commands` | the tool runs, in order, if any; each result slot `<tool>.<command>.result` is judged live. Absent for an anchoring judgment |
| `evidence.requires` | the chain heads whose slots are the goldens; derivable from `targets` and `established`, so checked rather than trusted, and written out because it is what an installer must provision first |
| `evidence.protocol` | the protocol directory the compiler writes and `attest` invokes; `dir:` instead names a hand-written protocol; `null` declares a judgment with no protocol yet |
| `evidence.compare` | for an offline judgment: `left` and `right` as heads and slot names, compared for equality over stored packages; no protocol |
| `assumptions` | what no measurement establishes: tool contracts, PATH resolution, the meaning of an exit code |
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
their golden sources, the ontology digest compiled from. A reviewer records
acceptance of a term as `reviewed: sha256:…` on the judgment, the one compiled
fact that flows back, and the compiler refuses a judgment whose current term
differs from its reviewed one.

What the compile rules guarantee for a passing judgment: the measured bytes
equal the sanctioned heads, the tool that ran is the blessed artifact, and the
verdict was computed in the same signed run. Everything else a pass is taken
to mean is an assumption, and `assumptions` is where it is written down.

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
| `judge/<judgment>` | a judgment with `targets` | the targets, then the commands in order, then the targets again | nobody: a judgment has no chain |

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
digests of the documents the compiler produces from the blessed ontology, so
a judgment protocol needs no chain of its own and its configuration is pinned
by the ontology's chain, `bless/Ontology`, an implicit artifact with
`content: bytes` whose location is `artifacts.yaml` itself. The `asp:*` and
`self` prov slots are the attestation stack's own tools, `Tool/cvm` and
`Tool/asp.readfile` and so on, and resolve the same way once declared; until
then they come from the ontology head's package.

`golden_provenance` in the appraisal record carries one entry per chain head
used. A target with no covering head fails closed, as today.

## 6. Invariants the compiler checks

1. Every target id in every compiled protocol is an artifact id declared here, and the same id compiles to the same measurement program everywhere.
2. Every chain is `bless/<artifact>` or `promote/<tool>.<command>`; nothing else is blessed.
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
- Which attesting place runs a judgment is a deployment fact; it is held for the workflow file.
- Gating. A judgment does not say who acts on it. Which promotes or blesses require which judgments is a workflow fact and belongs to a third file, workflow/gates, not yet drafted; a `requires: [<judgment>]` on a command in `artifacts.yaml` is the alternative if a third file is not wanted.
