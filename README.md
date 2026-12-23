# cvm-ledger

A small command-line tool and Python library that runs Copland protocols on the
CVM and records the resulting evidence bundles in a ledger: measure an artifact,
bless a measurement as the reference, appraise later measurements against it,
and move the records between hosts. It takes pre-populated protocol directories
and is otherwise agnostic to what produced them.

Design and build plan: [docs/design.md](docs/design.md).

Status: the build order is complete. Every verb works against the real CVM
(`feature/copland-provenance`), the `ledger-asps` asp-libs binaries and the
verified summarizer of copland-evidence-tools (branch
`feature/typecheck-prov-elab`, rebuilt against copland-spec `feature/prov`,
whose `TypeCheck` elaborates `prov`).

```bash
cvm-ledger measure   <protocol-dir> [--no-publish [-o <bundle-dir>]]
cvm-ledger publish   <bundle-dir>
cvm-ledger bless     <bid> [--note ...] [--supersedes <bid>...]
cvm-ledger provision <protocol-dir> [--note ...]
cvm-ledger promote   <protocol-dir> [--note ...] [--check <command>]
cvm-ledger in-sync   <promote-chain>
cvm-ledger concretize --spec <dir> --instance <file> [--root <name>=<path>]... -o <dir>
cvm-ledger conforms  <bid> | <protocol-dir> --instance <file>
cvm-ledger audit     <appraisal-bid> [--target <id>]... [--clause <name>] [--out <dir>] [--json]
cvm-ledger appraise  <bid> [--against [<chain>=]<bid>|blessing/<bid>]... [--strict] [--no-publish [-o <bundle-dir>]]
cvm-ledger attest    <protocol-dir> [--against ...]... [--strict]
cvm-ledger show      <bid>
cvm-ledger push      <ledger> [--no-backup]
cvm-ledger pull      <ledger> [--protocol <id>...] [--no-backup]
cvm-ledger backup
```

**Under a specification.** A release's specification (docs/artifact_ontology.md,
`examples/hamr/`) declares kinds of artifact, protocol templates and judgment
templates, and names no project; a project supplies an instance file.
`concretize` fills the templates from the instance file and writes the
protocol directories. A measurement of such a protocol archives the
specification, and its appraisal reads each target's golden from the chain
its kind names, `bless/<artifact>` or `promote/<tool>.<command>`; a kind
declared recorded, and what a promote itself writes, is measured under a
recording id and judged against nothing. A view, a region of a file, is
measured as the whole file and judged on the region only, by a region-aware
companion (asp-libs `region_appr`) that names the clauses that differ.
`audit` walks from an appraisal to the bytes on both sides of every target
and the blessing behind each reference, from the ledger alone. The record reads the verdict
apart: `result` (the tool's own verdict), `anchored` (every target matched
its reference), `stack` (the CVM's and ASPs' digests against the blessed
primitives), and `protocol`, which is not the CVM's verdict but the
conformance tool's: whether the term that ran is the template's instance for
the instance file a code-generation run recorded. A run is *accepted* when
its integrity, results and anchoring held, and *passed* when everything did
and the protocol conforms; the exit code follows the first, or the second
with `--strict`. `promote` runs a command that writes and advances its
reference if and only if the command exited cleanly and the run conforms;
it does not wait for its inputs to be blessed, and `in-sync` compares
afterwards what the reference run read with the blessed inputs. Without a
specification, one reference supplies everything, as before.
`examples/isolette` runs this end to end.

A ledger is named by a locator: a directory (file backend), `immudb://user@host:port/db`,
or `git:<clone path>` (a file ledger kept in a git clone; `push` commits and
pushes, `pull` fast-forwards first). `push` replays this ledger into the other;
`pull` takes the named protocols' blessing chains and bundles, or everything.

Before `push` or `pull` writes anywhere, this host's ledger is replayed in
full into `CVM_LEDGER_BACKUP`, a locator, normally `git:<clone>` whose origin
is a private GitHub repository, and the merge starts only once every record
is there and the push has landed. With no backup configured the command
refuses; `--no-backup` skips the step explicitly. `backup` runs the same
replay on its own. One backup repository per host.

A merged record must describe its package: the receiving ledger lays the
archived package out and refuses a record whose hashes, signature or role
disagree, re-extracts its key (the nonce) with the verified `NonceSlot`, recomputes the package's evidence type from its
archived term and input evidence with copland-evidence-tools' `TypeCheck`
and refuses a package whose type differs, and re-reads a pushed appraisal's
verdict with its own summarizer. The type check also runs at publish on the
host's own runs. A measurement that arrives by merge is then appraised
by the receiving host's own CVM against its own reference, so a ledger's
verdicts are its own; the pusher's appraisal is kept as the pusher's claim.

Exit codes: 0 pass, 1 a failing verdict, 2 an error or refusal.

```bash
python -m venv .venv && .venv/bin/pip install -e '.[dev,immudb]'
.venv/bin/python -m pytest
```

Configuration is read from `CVM_LEDGER_*` environment variables (see
`cvm_ledger/config.py`). Without immudb, `CVM_LEDGER_DIR=<dir>` keeps the
ledger as a hash-chained `ledger.jsonl` beside its `blobs/` in one directory
(single host; see the design doc, section 3). Tests start their own immudb
when the binary is on PATH and skip otherwise.
