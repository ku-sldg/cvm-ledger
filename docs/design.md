# cvm-ledger: design and carve-out plan

Status: plan, 2026-12-14. Decisions here were settled in discussion; the
"Deferred" section lists what was not.

## 1. What it is

`cvm-ledger` runs a Copland protocol on the CVM, publishes the signed evidence
bundle to an immudb ledger, and judges bundles against a blessed reference. It
is the client that HAMR hooks, CI and administrators call. It is carved out of
pybb's ledger path and stands alone; pybb keeps its own ledger layer with its
blackboard, repair ladders, goldens directories and demos (section 7).

It does not resolve artifact descriptions to measurement targets, parse HAMR
reports, or know about `artifacts.yaml`. That is offline tooling, built
separately, whose output is a protocol directory (section 3).

Dependencies: Python 3.11, pydantic, immudb-py, the built `cvm`, the ASP
binaries, and copland-evidence-tools for the verified per-target summary.

## 2. Interface

```
cvm-ledger measure   <protocol-dir> [--no-publish [-o <bundle-dir>]]
cvm-ledger publish   <bundle-dir>
cvm-ledger bless     <bid>
cvm-ledger appraise  <bid | bundle-dir> [--against <bid>] [--no-publish [-o <bundle-dir>]]
cvm-ledger attest    <protocol-dir> [--against <bid>] [--no-publish [-o <bundle-dir>]]
cvm-ledger provision <protocol-dir>
cvm-ledger show      <bid>
cvm-ledger push      <ledger>                      (section 12)
cvm-ledger pull      <ledger> [--protocol <id>...]  (section 12)
```

| Verb | Act | Ledger writes |
|---|---|---|
| `measure` | wrap the protocol's term as `lseq(prov(bseq(generate_nonce, M)), SIG)`, run the CVM, publish | `bundle/<bid>` |
| `publish` | publish a bundle-dir measured elsewhere; same package gives the same bid; a duplicate is refused | `bundle/<bid>`, or for an appraisal bundle-dir `bundle/<abid>` + `judged_by` |
| `bless` | mark a bundle as the reference for its protocol | `blessing/<bid>` |
| `appraise` | judge a bundle against the reference; print per-key verdicts | `bundle/<abid>`, `judged_by/<bid>/<abid>`, one transaction |
| `attest` | `measure` then `appraise`; measurement published first so a failed appraisal leaves it with `error` set | both |
| `provision` | `measure` then `bless`; no guard on tree or commit | both |
| `show` | print the record, its verdict if an appraisal, its provenance view, and any `nonce_reuse` incidents against it | none |
| `push` | replay this ledger's history into another ledger, blobs included | in the target |
| `pull` | replay the named protocols' blessing chains and their bundles from another ledger into this one; everything with no `--protocol` | `blessing/`, `bundle/`, `nonce_reuse/` |

Flags. `--no-publish` on `measure`, `appraise`, `attest` only: write nothing
to the ledger; `provision --no-publish` is refused. `-o <bundle-dir>` names
where `--no-publish` output goes (default: a temp dir printed on stdout; for
`appraise <bundle-dir>` the default is `<bundle-dir>/appraisal/`; for
`appraise <bid> --no-publish` it is required). `--against <bid>` picks the
reference instead of the latest blessing. No role flag, no key flag, no
format flag.

Exit codes: 0 done (for `appraise`/`attest`: every target passed); 1 at
least one target refused; 2 the act could not be performed (CVM error, no
reference, unknown or duplicate bid, ledger unreachable, invalid directory).

Reference selection: `--against`, else the head of the protocol's blessing
chain (section 12), else refuse. A forked chain or a reference with a
`nonce_reuse` incident against it is refused. There is no auto-reference
fallback.

Signing: every bundle is signed and carries a nonce, by convention (decided
2026-12-15; the earlier assurance levels, minimum and per-protocol
exceptions are gone). The layout refuses a package without either, so no
unsigned or un-nonced bundle reaches any ledger by publish or by merge. Which
`sig` ASP signs is recorded as the verifying key's fingerprint
(`committer_fp`).

Configuration (environment `CVM_LEDGER_*` or a config file, never flags):
CVM binary, ASP directory, PATH prepend; ledger host, port, db, user,
password file, or a file-ledger directory (`CVM_LEDGER_DIR`); verifying key
path; backup locator; state dir (appraiser id, immudb root state, the immudb
backend's blob store).

## 3. Directories

`<protocol-dir>`, input only, written by offline tooling:

| File | Holds |
|---|---|
| `term.json` | the bare measurement term `M`; each ASP node carries `ASP_TARG_ID`; no `SIG`, `APPR`, nonce or `prov` |
| `asp_args.json` | `{asp_id: {key: args}}`; no `golden_b64` |
| `session.json` | places, `Session_Context.ASP_Types` and `ASP_Comps` (which appraiser judges which measurement ASP), key paths |
| `manifest.json` | the CVM manifest |

One check on load: each node's stamped `asp_targid` equals its key in the
map (pybb's drift guard, unchanged).

`<bundle-dir>`, one CVM run, written by `--no-publish`, read by `publish`
and `appraise`:

| File | Holds |
|---|---|
| `manifest.json` | the manifest exactly as sent to the CVM |
| `request.json` | the `ProtocolRunRequest` exactly as sent: wrapped `TERM`, `ATTESTATION_SESSION`, initial `EVIDENCE` |
| `response.json` | the CVM's stdout verbatim |
| `bundle.json` | `{protocol_id, measured_at, tool_version, role}`; for `role: appraisal` also `judged: <bid>`, `against: <bid>` |
| `appraisal/` | optional nested bundle-dir of the appraisal, written by `attest --no-publish`; `publish` publishes parent then child |

Nothing derived is stored: bid, hashes and slot layout are computed at
publish or appraise time from these files.

**Storage.** Every ledger owns a blob store: content-addressed files
`<sha256>.json.gz` (a CVM response) and `<sha256>.json` (an input as sent, or
an appraisal's component list). A record's blob locations are those
filenames, relative to whichever store holds them, so a receiving store
resolves by hash and no record is rewritten when a ledger moves or is pushed.
The immudb backend keeps its store under the state dir. The file backend is
one directory, `CVM_LEDGER_DIR` (decided 2026-12-15):

    <ledger-dir>/
      ledger.jsonl   one transaction per line: {tx, ts, prev, entries:[{key, value, content_sha256}], hash}
                     hash = sha256(prev || canonical({tx, ts, entries})); refused on any broken link
      ledger.lock    advisory flock held for a write: catch up, re-check keys, append, fsync
      blobs/         the blob store

It is a single-host store: `flock` is advisory and local. A tail without its
newline is another writer mid-append to a reader, and a torn file to a
writer, which refuses. Porting a file ledger to immudb is replaying its
transactions in order through the same write path and copying `blobs/`.

## 4. Semantics that differ from pybb

- **Goldens come from the reference bundle, for every target.** pybb puts
  `golden_b64` into `asp_args.json` at provisioning and takes only the
  `prov:*` goldens from the reference. cvm-ledger injects, for each
  appraiser event, the reference's RawEv slot for the same target id, and
  `MISSING_GOLDEN_B64` when the reference has no such slot. This is pybb's
  `inject_prov_goldens` generalised to all slots. Protocol directories
  therefore carry no goldens and need no provisioning step.
- **No `provision` role.** A reference is a measurement bundle with a
  `blessing` record.
- **Split shape only; `prov` always.** pybb's `combined` shape and the
  `episode`/`manual`/`interval` prov policies are dropped.
- **Judged bundles are measurements.** Appraisal of an appraisal bundle, and
  the goldens audit of one, are out.
- **Bare `M` in the protocol dir.** pybb fixtures store
  `lseq(lseq(M, SIG), APPR)` and strip it at run time; cvm-ledger stores `M`.

## 5. Ledger schema v1

`schema: "cvm-ledger/v1"`. Records `bundle/<bid>`, `blessing/<bid>`,
`judged_by/<bid>/<abid>`, `nonce_reuse/<bid>/<rawev_sha256>`. The envelope
and bundle fields are pybb-ledger v4's with these changes: `pybb_version`
becomes `tool_version`; role is `measurement | appraisal`; `shape` and
`provision` are removed; `mirror` and `restore` records are not written.
Added 2026-12-15 (section 12): `blessing.supersedes`, a list of the bundle
bids whose blessings this one replaces; and the `nonce_reuse` record.
Removed 2026-12-15: the assurance levels, `exception_reason`, `freshness`
and the mirror's `assurance` column; `signature` is required on every
bundle. Fresh database; existing fixtures and recordings are re-recorded,
not migrated.

## 6. Carve-out: module map

From `pybb/pybb/attestation/`, line counts as of today.

| Module | Lines | Disposition |
|---|---|---|
| `copland.py` | 294 | move as `cvm_ledger/copland.py` |
| `client.py` | 200 | move as `cvm_ledger/cvm.py`; `ProtocolDir` loses `prebuilt_request` and golden handling |
| `ledger_common.py` | 53 | move |
| `ledger.py` | 1147 | move as `cvm_ledger/ledger.py`; drop `provision` role, `ProvisionInfo`, `shape`, `MirrorRecord`, `RestoreRecord`, `golden_root`, `evidence_repo`, `shapes`, `prov` policy from `LedgerConfig`; rename env prefix; keep `FileLedger` |
| `ledger_immudb.py` | 302 | move; drop the SQL mirror of mirror/restore records |
| `ledger_runs.py` | 1471 | move as `cvm_ledger/runs.py`; drop `_attest_combined`, `lift_measurement`, `hash_branch`'s combined path, `audit_*`; generalise golden injection (section 4); `measure`, `attest`, `appraise_bundle`, `fetch_bundle`, `build_bundle_record`, `request_files` stay |
| `ledger_prov.py` | 635 | move as `cvm_ledger/prov.py`; drop `prov_wrap`, `note_prov`, `ensure_reference`, `reference_for`'s fallbacks; keep `blessings`, `latest_blessing`, `bless`, `named_reference`, `prov_view_of`, `verify_prov`, `reproduce` |
| `appraisal.py`, `summarizer.py` | 259 + 164 | move; drop the legacy walker fallback in `summarizer`; `ComponentResult`, `Verdict` are the public verdict models |
| `ledger_repo.py` | 668 | stays in pybb (git evidence mirror) |
| `provision.py`, `tools.py`, `baseline.py`, `readiness.py`, `snapshot.py` | | stay in pybb |

New in cvm-ledger: `cli.py` (argparse, the seven verbs), `bundle_dir.py`
(read/write the layout of section 3), `config.py` (`CVM_LEDGER_*`).

The two blackboard couplings (`provision.py` imports `Blackboard`;
`tools.py` imports `provision.carry_goldens`) do not need breaking: neither
module moves. They were only a problem while provisioning was in scope.

## 7. pybb: no switch (decided 2026-12-14)

pybb keeps its own ledger layer. The carve-out dropped on purpose what
pybb's layer is built on: the `provision` bundle role, bundle shapes and
the combined run, the prov policy wrapper, golden checks, provenance
verification, reproduction, snapshots and the mirror repo. Replacing pybb's
imports would mean removing those features from about sixty files, ten
test files and eleven examples, and re-recording every fixture. That is a
research-tool refactor, not a dependency change, and it is not what
cvm-ledger is for. The two tools share one immudb only once their schemas
are reconciled; until then each has its own database.

## 8. Build order

1. **Skeleton and models.** pyproject, `copland.py`, `ledger.py` (schema v1),
   `ledger_immudb.py`, `FileLedger`, `config.py`. Exit: `test_ledger.py` and
   `test_ledger_immudb.py` pass under the new names.
2. **`measure`, `publish`, `bless`, `show`.** `cvm.py`, `runs.py` measurement
   half, `bundle_dir.py`, `prov.py` blessing functions, `cli.py`. Exit: the
   smoke fixture measures to a bundle-dir, publishes to an ephemeral immudb,
   and the same package re-published is refused.
3. **`appraise <bid>`, `attest`, `provision`.** Golden injection from the
   reference for all targets; verified summarizer; verdict printing (interim
   format). Exit: smoke flow of section 9 passes with exit codes 0 and 1.

Steps 1 through 3 landed 2026-12-14. The pybb switch planned as step 4 was
dropped (section 7).

## 9. Smoke test

Fixture: pybb's `tests/fixtures/isolette_sysmlv2_rust_props` with the term
reduced to its `bseq(readfile × 5)` and `golden_b64` removed from
`asp_args.json`; appraiser `model_slices_appr` via `ASP_Comps`.

```
provision props/            -> r1 blessed
attest    props/            -> exit 0, every target passed
<edit one SysML file>
attest    props/            -> exit 1, that file's key refused, others pass
appraise  <m2> --against r1 --no-publish -o out/   -> same verdict, nothing new in the ledger
publish   out/              -> bundle/<abid2> + judged_by/<m2>/<abid2>; a second publish is refused
show      <abid2>           -> verdict and prov view
```

## 10. Deferred

- Verdicts JSON shape: interim is the pydantic dump of `Verdict` and
  `ComponentResult`, marked unstable.
- Unsigned judged bundles under `--no-publish`. Until decided,
  `appraise <bundle-dir>` and `attest --no-publish` are not built; `appraise`
  takes a bid only.
- `show` printer format, including any lifecycle-json-schema output.
- A `request` verb emitting request files for a Python-free attester.
- Whether to require a ledger always and drop every `--no-publish`, with the
  file backend as the zero-infrastructure default (discussed 2026-12-15).
- A `verify <bundle-dir>` verb: re-check an appraisal bundle offline against
  its judged and reference bundles (binding, goldens used, summarizer).

## 11. Risks

- Deriving every golden from the reference assumes each appraiser compares
  its slot against `golden_b64` bytes. `model_slices_appr` and
  `goldenbytes_appr` do; any appraiser that reads a golden from a file or
  from `asp_args` another way will need the reference slot written there
  instead. Checked in step 3 against the ASPs the isolette tiers use.
- "Latest blessing" was transaction order, which a merge does not preserve.
  Resolved by the blessing chain of section 12.
- Re-recording fixtures needs the `ledger-asps` asp-libs branch and CVM
  `feature/copland-provenance` or their merged successors; pin them in the
  README when step 2 lands.

## 12. Sync between ledgers (decided 2026-12-15)

A ledger is an ordered history of transactions over content-keyed, immutable
records, plus a blob store. Three backends implement that interface: `file`
(section 3), `immudb`, and `git`. One operation moves records between any
two of them.

### The git backend

`GitLedger` is a `FileLedger` whose directory is a clone: `ledger.jsonl` and
`blobs/` are what is committed. A sync does `git pull --ff-only` before
reading and one commit plus `git push` after writing, so each push is one
reviewable commit and `git log` is the push history. No records-as-files
tree and no `mirror` record: the chain is the witness. Each journal line
written by a sync carries `from: {db, tx, head}` naming the source ledger,
the source transaction it replays and the source head at the time, inside
the chain hash. A push rejected because the remote moved leaves the commit
local and says to rerun; the next sync fast-forwards first, and the replay
is idempotent. The repository is private: packages may carry raw model
bytes.

### Sync

`sync(source, target, filter)` walks the source history in order, groups
entries by source transaction, and writes each group the target lacks as one
target transaction, through `commit_bundles` and `commit_blessing`, after
copying the blobs the records point at into the target's store. Rules:

- A key already in the target with identical bytes is skipped.
- A `bundle/` key already in the target with different bytes records a
  `nonce_reuse` incident in the target and aborts. Any other key with
  different bytes aborts without a record: it cannot happen with honest
  content-derived keys.
- A group whose dependencies the target lacks (an appraisal's judged bundle
  or reference, a blessing's bundle or the blessings it supersedes) aborts
  naming what is missing. The operator pushes that source first. No deferred
  queue, no reordering.
- The target assigns its own transaction numbers. Relative order from one
  source is preserved; order between sources is arrival order, which is why
  nothing may depend on transaction order for meaning.

Sync is restartable at any point by the first rule. `push <ledger>` is
`sync(this, other, everything)`; `pull <ledger>` is `sync(other, this,
references)`, where references are the blessing chain heads of the named
protocols with the bundles they bless, their blobs, and any `nonce_reuse`
incidents against those bundles. `pull` with no `--protocol` takes
everything: the restore path.

A ledger is named by a locator: a directory (`file`), `immudb://user@host:port/db`
(password from the configured secret), or `git:<clone path>`.

### Backup before a merge (decided 2026-12-15)

A merge writes into a ledger, and the ledger it writes into is the one copy
of that host's evidence. So the convention: before `push` or `pull` writes
anywhere, the host's own ledger is replayed in full into its backup,
`CVM_LEDGER_BACKUP`, a locator, normally `git:<clone>` with a private GitHub
origin so the evidence leaves the host. `backup()` is `sync` over everything
followed by a check that every key of the local history exists in the
backup; it fails closed on no configured backup, a replay that stopped, a
missing record, or a rejected push, and the merge never starts. `--no-backup`
is the explicit opt-out; `backup` runs the step alone. A backup repository
is a ledger like any other, so several hosts could share one, but a nonce
reused between two hosts would then stop one host's backup: one repository
per host.

### Ingest (decided and built 2026-12-15)

A record arriving by merge is checked against its own archived package and
then judged by the receiving host, with the machinery that already exists:

- **Describe.** The package laid out against its archived session gives the
  nonce, bid, RawEv hash and count, response hash, signature and role (a
  `hashevidence` span). Each must equal the record's field; for an appraisal
  the binding must equal the judged bundle's RawEv hash and the judged bundle
  must be a measurement in the target (or in the same source transaction).
  The bid is the key, so this layout was unavoidable; it is one function.
- **Re-read.** A pushed appraisal's verdict and components are re-read by
  the receiving host's summarizer, so the `verdict` field is the summarizer's
  and not the pusher's.
- **Appraise.** Every measurement that arrived is appraised by the receiving
  host's own CVM against its own chain head, after the whole replay, under
  the host's own appraiser id: `attest`'s second half with the merged package
  as input. `sig_appr`, the companion appraisers and `hashevidence` do the
  verification that a Python re-derivation would have had to copy. Skipped
  when the protocol has no reference, when the bundle is the reference, and
  when this host's appraiser already judged it (a push of one's own attest).
  A forked chain or a CVM error stops the report; `appraise <bid>` is the
  manual recovery.

A ledger's verdicts are its own: sites attest, the receiving ledger
appraises, and a site's appraisal is evidence of what the site saw, not what
anyone relies on. Backups copy blind (`check=False`): they are a faithful
copy of a ledger that has already judged its contents. The earlier plan of a
twelve-check Python verifier with a key-and-summarizer policy (section 13's
first gap) is superseded by this; its one residue is that the receiving host
must be a CVM host with the ASPs and the summarizer, which the admin machine
is.

### The blessing chain

A blessing names the blessings it replaces: `supersedes: [<bundle bid>...]`.
The reference for a protocol is the chain head, the blessing no other
blessing supersedes. Two heads is a fork: `appraise` refuses until an
operator blesses a bundle superseding both. `bless` supersedes the current
head by default, takes `--supersedes <bid>...` to resolve a fork, and refuses
to supersede a blessing that is already superseded. `commit_blessing` requires
every superseded blessing to be in the ledger, so a chain never arrives out
of order. Transaction order no longer carries meaning for blessings.

### The nonce-reuse incident

An honest collision of two 32-byte CSPRNG nonces does not happen. A repeated
nonce is either the same package twice (identical bytes: nothing happened)
or a different package under a nonce already used: a broken nonce source (a
cloned VM, a seeded or stubbed ASP, the wrong binary) or a replay. The bundle
keyspace keeps one package per nonce, first writer wins, and the second
package is never a bundle under any key. The event is recorded instead:

    nonce_reuse/<bid>/<rawev_sha256 of the incoming package>
      bid, protocol_id, role          the clashing key and what the incoming package claimed to be
      existing: {response_sha256, rawev_sha256, protocol_id, appraiser_id, committer_fp}
      incoming: {response_sha256, rawev_sha256, protocol_id, blob}
      envelope                        who observed the clash and when

The incoming package is archived in the blob store for forensics. The record
depends on `bundle/<bid>` existing. `publish` and `attest` exit 2 naming the
incident key and saying the nonce source on this host is suspect; sync
records it in the target and aborts. First writer wins is a storage rule,
not a verdict: the first package may be the attacker's, and the ledger keeps
both so the operator can decide. A bundle with an incident against it is
refused as a reference, and `show` prints its incidents.

### Build order (all landed 2026-12-15)

1. `nonce_reuse`: the record, the distinction in `commit_bundles`, `show`,
   reference refusal.
2. The blessing chain: `supersedes`, head and fork logic, `bless --supersedes`.
3. `sync.py` with the file and immudb backends; `push`, `pull`, locators.
4. `GitLedger`. The scenario below runs on the real CVM as a smoke test.
5. Backup before a merge: `backup()`, the `backup` verb, `--no-backup`.
6. Ingest: `check_bundle`, `Ingest`, local appraisal of merged measurements.

### Scenario

Admin workstation C runs a local immudb; build host A and CI runner B run
file ledgers; R is a private GitHub repository.

1. C: `provision` on the known-good tree; `push git:R`.
2. A: `pull git:R --protocol P`; `attest`. B likewise.
3. A, B: `push immudb://…C/…`, or carry the directory to C and push from it.
4. C: `push git:R`. One commit.
5. C blesses a new reference, superseding the head; pushes. A's next `pull`
   moves its head; A's older appraisals still name the reference they used.
6. A fresh machine: `pull git:R` with no protocol, into a new immudb.

Trust properties and assumptions of this flow are analysed separately once
the mechanism is settled: the writer identity in each record versus the
identity of whoever pushed it, a central ledger accepting bundles it has not
itself appraised, and who may advance a blessing chain.

## 13. Trust analysis of the sync flow (2026-12-15)

What the mechanism of section 12 proves, what it assumes, and where a claim
is only a claim. Grounded in the code as built: `sig` signs the flattened
RawEv bytes under it; `sig_appr` verifies with the public key compiled into
it; a receiving ledger re-derives nothing from a pushed record's package;
`appraiser_id` is a random label in a file and `committer_fp` the
fingerprint of whatever public key path the writer configured.

### Parties and what each is trusted for

| Party | Trusted for | Not trusted for |
|---|---|---|
| The measuring host: CVM, measurement ASPs, `sig` with its key | reading the targets honestly and drawing a fresh nonce | nothing else; its claims are what the rest checks |
| The appraising host: CVM, companion ASPs, summarizer | comparing slots against the goldens it was handed | choosing the goldens: those come from the reference |
| The operator who blesses | deciding which bundle is the reference | being distinguishable from any other writer (see gaps) |
| A ledger backend | keeping what it was given and showing the same history to everyone | the truth of record fields it did not derive |
| A pusher | having write access | the content it pushes; nothing it pushes is re-verified today |
| GitHub, the immudb server, a file system | availability and, with proofs or a chain, tamper evidence | confidentiality; packages carry raw file bytes |

### Properties that hold, and what each rests on

- **A package cannot be altered after signing.** The slots are signed; a
  changed byte fails `sig_appr`. Rests on the signing key being held only by
  honest measuring hosts (see the first gap).
- **One package per nonce, everywhere.** Content-derived keys with a
  must-not-exist precondition in every backend, re-checked under the file
  ledger's lock and server-side in immudb. A second package under a used
  nonce is never a bundle and is recorded as an incident. Rests on nothing
  but the storage rule.
- **An appraisal is bound to the bytes it judged.** The `hashevidence` slot
  of the appraisal package must equal the judged bundle's RawEv hash, checked
  when the record is built. A forged pointer from a passing appraisal to a
  different measurement fails this check.
- **A verdict is re-checkable.** The appraisal package is kept; anyone with
  the summarizer can re-read the verdicts from it. The summary's correctness
  is a theorem of copland-evidence-tools.
- **History is tamper-evident to a reader with an anchor.** immudb proves
  inclusion and consistency against a root state the client holds; the file
  chain refuses any altered or removed line; a synced transaction's `from.head`
  pins the source's head at the time, so ledgers that sync with each other
  anchor one another's pasts. Rests on the reader having seen an earlier head
  (trust on first use); a reader with no anchor cannot tell a rewritten chain
  from the original.
- **A merge cannot silently change which reference a site uses.** The chain
  head is explicit; a fork refuses rather than picks. Rests on the chain
  rule alone.
- **Replay is idempotent and stops rather than guesses.** Identical records
  skip; a clash or a missing dependency stops the replay naming it.

### Assumptions, in order of weight

1. **The attester is honest.** Everything above establishes integrity and
   provenance of records, not honesty of measurement. A measuring host that
   lies about a file's bytes produces a valid, signed, fresh-looking package.
   This is the standard remote-attestation position: the root of trust is
   the measuring stack, and the ledger adds nothing to it.
2. **The signing key is private to honest attesters.** Today it is not: one
   keypair is compiled into every `sig` and `sig_appr` binary from
   `common_files/unsecure_*_dont_use.pem`. Anyone who can build asp-libs can
   sign. With that key, a packaged copy of the reference's slots under a fresh
   nonce passes appraisal. Nothing in the ledger can detect this, because the
   nonce is drawn by the attested system itself, so every record is post-hoc
   evidence, and the provenance slots are bytes like any other.
3. **Writer identity is a label.** `appraiser_id` is generated locally and
   `committer_fp` is self-reported. Records say who wrote them; nothing
   proves it. After a merge, the central ledger holds records from many
   writers with no way to tell them apart that an attacker could not copy.
4. **Access to a ledger is authority over it.** Whoever can write to a ledger
   can bless, and a pushed blessing that supersedes the head moves every
   puller's reference. Whoever can write to the git remote can rewrite
   history for readers with no anchor. GitHub branch protection and immudb
   users are the controls, and both are outside the ledger's own model.
5. **Pull is trust in the source.** Pulling a protocol's chain from a ledger
   adopts its blessings. Two independent blessers produce a fork, which
   fails closed; one dishonest source does not.
6. **Clocks and versions are self-reported.** `created_at` and `tool_version`
   come from the writer.

### Gaps, with the mitigation for each

- **Nothing is re-derived on ingest.** A pusher can send a record whose
  fields do not describe its package: a forged `rawev_sha256`, a claimed
  signature, a wrong role or protocol. The record validator checks only that
  the bid hashes the stated nonce. Appraisal would catch the mismatch for
  that one bundle, but `show`, the chain head, and `pull` trust the record.
  *Closed 2026-12-15 (section 12, Ingest):* a merged record must describe
  its package, pushed verdicts are re-read, and every merged measurement is
  appraised by the receiving host's own CVM. The golden audit became
  unnecessary: the target no longer relies on a pushed appraisal's goldens,
  it makes its own appraisal against its own reference.
- **The evidence type is unsigned.** Target labels (`asp_targid`) live in the
  EvidenceT, which the signature does not cover. Relabelling cannot forge a
  pass, since every slot must still equal the golden of the label it
  carries, but it can misattribute a failure or hide which target was
  measured. The signed `prov:input:term` slot pins the term that was sent,
  and the term carries the labels, so the check exists in principle: the
  EvidenceT's events must agree with the archived term. *Mitigation:* that
  agreement check, at appraisal and on ingest.
- **One shared, published signing key.** *Mitigation:* a key per measuring
  host, held in hardware where the host has it (`sig_tpm` is named in
  `SIG_ASPS` and not built), the public keys enrolled in the ledger as
  records, and `committer_fp` checked against them on ingest. This turns the
  signature from "made by some CVM" into "made by this host".
- **Blessings are unauthenticated.** *Mitigation:* a blessing carries a
  signature by an operator key over its canonical content, and a ledger
  accepts into a protocol's chain only blessings signed by a key enrolled
  for that protocol. This is the one record kind whose authority matters
  independently of the CVM, so it is the one to sign at the record level.
- **No verifier-chosen nonce.** A relying party who wants freshness rather
  than post-hoc evidence must supply the nonce: `attest --nonce <hex>` from
  the verifier, with the nonce ASP reporting the supplied value and the
  record carrying the verifier's nonce. Deferred: HAMR lifecycle attestation
  is post-hoc by nature.
- **No anchor for a first-time reader of the git ledger.** *Mitigation:*
  publish the head hash out of band (a signed tag, a line in the project's
  own repository), and protect the branch against force-push.

### What this means for the scenario

Within a deployment that controls its hosts, the flow is sound: a site's
appraisal result is bound to the bytes it judged, judged against a reference
the chain names, and reaches the central ledger and the mirror unaltered and
exactly once. What the flow does not yet do is let the central ledger
distinguish an honest site from a dishonest one, or check that what a site
pushed is what its package says. The first gap's mitigation closes the
second half of that at small cost and should be built next; the key work
closes the first half and is the larger project.
