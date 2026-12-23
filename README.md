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
cvm-ledger promote   <protocol-dir> [--note ...]
cvm-ledger in-sync   <promote-chain>
cvm-ledger appraise  <bid> [--against [<chain>=]<bid>|blessing/<bid>]... [--strict] [--no-publish [-o <bundle-dir>]]
cvm-ledger attest    <protocol-dir> [--against ...]... [--strict]
cvm-ledger show      <bid>
cvm-ledger push      <ledger> [--no-backup]
cvm-ledger pull      <ledger> [--protocol <id>...] [--no-backup]
cvm-ledger backup
```

**Appraisal under an ontology.** A protocol directory whose `meta.json`
names an `artifacts.yaml` (docs/artifact_ontology.md) is measured under it,
and the measurement archives it. Its appraisal then reads each target's
golden from the head of the chain the ontology names for that artifact,
`bless/<artifact>` or `promote/<tool>.<command>`, and the run's own
configuration from the head of the protocol's own chain. Components fall
into classes, and the record reads them apart: `result` (the tool's own
verdict), `anchored` (every target matched its head), `protocol` and `stack`
(the run's documents and its binaries: `blessed`, `unblessed` or `changed`
against that head). A run is *accepted* when its integrity, results and
anchoring held, and *passed* when every class did; the exit code follows
the first, or the second with `--strict`. What a promote itself writes is
measured under a recording id and judged against nothing. `promote` runs a
command that writes and advances its reference if and only if the command
exited cleanly: it does not wait for its inputs to be blessed, and `in-sync`
compares afterwards what the reference run read with the blessed inputs.
Without an ontology, one reference supplies everything, as before.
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
