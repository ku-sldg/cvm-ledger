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
binaries, and copland-evidence-tools for the verified per-target summary and
the evidence-type check (its `TypeCheck` action; branch
`feature/typecheck-prov-elab`, which elaborates `prov` and merges the
`prov:*` context before typing, built against the pinned copland-spec
`feature/prov` with `Prov_Context.v`).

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
| `measure` | wrap the protocol's term as `lseq(prov(bseq(generate_nonce, M)), SIG)`, run the CVM, publish (section 14 replaces the nonce block with a requester nonce) | `bundle/<bid>` |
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
(`committer_fp`). `committer_fp` and `appraiser_id` are labels that select
the verifying key; authorship is what `sig_appr` establishes under that key
(section 13).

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

- Nonce redesign (section 14): requester-issued `nonce_evt`, nonce goldens
  in `GlobalContext`, `check_nonce`, verified extraction. Design only.
- Restoring `CPY` (an identity phrase) to Copland, so the nonce can sit
  aside without the `nonce_hold` ASP and its slot (section 14).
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
- Key management: a key per host, enrolled public keys, `sig_appr` selecting
  the key by the record's `committer_fp` / `appraiser_id` label (section 13).
- Appraisal policy: required companion ASPs or blessed CVM input
  configurations for an appraiser; when a blessing is itself appraised.
- *Done locally 2026-12-15:* `merge_prov_context` moved from the CVM into
  copland-spec `Prov_Context.v`; the CVM imports it and evidence-tools
  merges before both `TypeCheck` and `APPSUMM`, so the tools compute
  against the context the CVM ran with and a bare session is accepted.
  The ledger's own `prov:*` session entries are now redundant but harmless.
- `typeof` versus `eval`: settled 2026-12-16 as intentional. The CVM is the
  permissive runtime and runs phrases `TypeCheck` refuses (`lseq hashfile
  hashfile`, confirmed 2026-12-15); `typeof` is the discipline, unenforced
  by the CVM. The ledger types every phrase it writes before running it
  (`check_term_typed`) and shapes its phrases to type (section 14).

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
- **Type.** The packaged EvidenceT must equal what copland-evidence-tools'
  `TypeCheck` computes from the archived term, input evidence and session
  (`check_evidence_type`, built 2026-12-15). The same check runs at publish
  on the host's own runs, so a host never records an ill-typed package.
- **Re-read.** A pushed appraisal's verdict and components are re-read by
  the receiving host's summarizer, so the `verdict` field is the summarizer's
  and not the pusher's.
- **Appraise.** Every measurement that arrived is appraised by the receiving
  host's own CVM against its own chain head, after the whole replay, under
  the host's own appraiser id: `attest`'s second half with the merged package
  as input. `sig_appr`, the companion appraisers and `hashevidence` do the
  verification that a Python re-derivation would have had to copy. Skipped
  when the protocol has no reference, when the bundle is the reference, and
  when this host's appraiser already judged it (a push of one's own attest);
  that last skip reads the `appraiser_id` label and is sound only once the
  appraisal's signature verifies under the host's key (section 13).
  A forked chain or a CVM error stops the report; `appraise <bid>` is the
  manual recovery.

A ledger's verdicts are its own: sites attest, the receiving ledger
appraises, and a site's appraisal is evidence of what the site saw, not what
anyone relies on. Backups copy blind (`check=False`): they are a faithful
copy of a ledger that has already judged its contents. The earlier plan of a
twelve-check Python verifier with a key-and-summarizer policy is superseded
by this (section 13); its one residue is that the receiving host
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

## 13. Trust analysis of the sync flow (2026-12-15, revised for Ingest)

What the mechanism of section 12 proves, what it assumes, and where a claim
is only a claim. Grounded in the code as built: `sig` signs the flattened
RawEv bytes under it; `sig_appr` verifies with the public key compiled into
it; a merged record is laid out against its archived package and refused
unless it describes it; a pushed verdict is re-read; every merged
measurement is appraised by the receiving host's own CVM. `appraiser_id`
and `committer_fp` are labels on the record, not slots in the package.

### Identity is a label; authorship is a signature (decided 2026-12-15)

The record's identity fields do not establish who made a bundle. They tell
the verifier which key to verify under: `committer_fp` names the key that
should verify a measurement's `sig` slot, `appraiser_id` names the appraiser
whose key should verify an appraisal's `sig` slot. Authorship is established
when `sig_appr`, inside the CVM, verifies the package's signature under the
key the label selects. A record labelled with another host's id but signed
by a different key fails that verification; the label is unforgeable only
to the extent the key is private. Today one keypair is compiled into every
`sig` and `sig_appr`, so the label selects nothing and authorship is not yet
checkable. The design position stands regardless of that: nothing in the
ledger is to treat a label as proof, and the one place that does (the
already-judged skip in `appraise_locally`) is to be read as resting on key
management, not on the label.

### Parties and what each is trusted for

| Party | Trusted for | Not trusted for |
|---|---|---|
| The measuring host: CVM, measurement ASPs, `sig` with its key | reading the targets honestly and drawing a fresh nonce | nothing else; its claims are what the rest checks |
| An appraising site: CVM, companion ASPs, summarizer | its verdict as evidence of what that site saw | anything the receiving ledger relies on; the ledger appraises for itself |
| The receiving host: CVM, companion ASPs, summarizer | the ledger's own verdicts and the re-read of pushed ones | choosing the goldens: those come from its chain head |
| The operator who blesses | deciding which bundle is the reference | being distinguishable from any other writer (key management) |
| A ledger backend | keeping what it was given and showing the same history to everyone | the truth of record fields it did not derive |
| A pusher | having write access | record fields (describe re-derives them), verdicts (re-read), judgments (the ledger makes its own), identity labels (signature, once keys are per host) |
| GitHub, the immudb server, a file system | availability and, with proofs or a chain, tamper evidence | confidentiality; packages carry raw file bytes |

### Properties that hold, and what each rests on

- **A package cannot be altered after signing.** The slots are signed; a
  changed byte fails `sig_appr`. Rests on the signing key being held only by
  honest hosts.
- **A merged record describes its package.** `describe_package` laid against
  the archived session gives the nonce, bid, RawEv hash and count, response
  hash, signature slot and role; each must equal the record's field, or the
  merge stops naming the bundle. For an appraisal the `hashevidence` binding
  must equal the judged bundle's RawEv hash, and the judged bundle must be a
  measurement in the target or the same source transaction. Rests on the
  blob store refusing bytes that do not hash as stated. Structural, not
  cryptographic: the signature is located, not verified, here.
- **A package's evidence type is its term's.** The EvidenceT is a function
  of the term, the input evidence type and the session, all pinned by the
  signed `prov:input:*` slots; copland-evidence-tools recomputes it
  (`typeof_fix`, with its correctness proof) and the ledger refuses a
  package whose EvidenceT differs, at publish and on merge. A relabelled
  target is caught here. Rests on the tool, and on the archived term being
  the one the CVM ran, which the signed `prov:input:term` digest gives.
- **A pushed verdict is the summarizer's reading.** The APPR branch of the
  archived package is re-summarized on the receiving host; `passed`, the
  component count, the failing list and the components blob must agree.
- **A ledger's verdicts are its own.** Every merged measurement is appraised
  by the receiving host's CVM against the receiving ledger's chain head,
  under the host's appraiser id, after the whole replay. `sig_appr` verifies
  the signature, `nonce_appr` the nonce's shape, `goldenbytes_appr` every
  measured and `prov` slot against the reference. A site's pushed appraisal
  sits beside it as that site's evidence. Skipped when the protocol has no
  reference, when the bundle is the head, and when this host already judged
  it. Rests on the receiving host being an honest CVM host.
- **The appraiser's inputs are in the evidence.** The appraisal runs under
  the manifest, session and term archived with the judged bundle, and the
  appraisal's own `prov` block records the manifest, session and term it ran
  under and the digests of the ASPs it dispatched. Which companions judged
  what is therefore read from the package, not assumed. Pinning those to
  blessed configurations is policy, below.
- **One package per nonce, everywhere.** Content-derived keys with a
  must-not-exist precondition in every backend, re-checked under the file
  ledger's lock and server-side in immudb. A second package under a used
  nonce is never a bundle and is recorded as an incident.
- **An appraisal is bound to the bytes it judged.** The `hashevidence` slot
  must equal the judged bundle's RawEv hash, checked when the record is
  built and again on merge.
- **History is tamper-evident to a reader with an anchor.** immudb proves
  inclusion and consistency against a root state the client holds; the file
  chain refuses any altered or removed line; a synced transaction's
  `from.head` pins the source's head at the time. Rests on the reader having
  seen an earlier head.
- **A merge cannot silently change which reference a site uses.** The chain
  head is explicit; a fork refuses rather than picks.
- **Replay is idempotent and stops rather than guesses.** Identical records
  skip; a clash, a missing dependency or a record that does not describe its
  package stops the replay naming it.

### Assumptions, in order of weight

1. **The attester is honest.** Everything above establishes integrity,
   provenance and self-consistency of records, not honesty of measurement.
   A measuring host that lies about a file's bytes produces a valid, signed,
   fresh-looking package that the receiving host's appraisal passes. Ingest
   does not touch this; the root of trust is the measuring stack.
2. **The receiving host is honest and complete.** The ledger's verdicts rest
   on its CVM, ASPs and summarizer. A ledger without a CVM cannot ingest;
   it can only be a backup, which copies blind.
3. **The signing key is private to honest hosts.** Today it is not: one
   keypair from `common_files/unsecure_*_dont_use.pem` is in every binary.
   With it, a packaged copy of the reference's slots under a fresh nonce
   passes appraisal anywhere, and an identity label can be worn by anyone.
   Key management is orthogonal to this design and deferred (section 10).
4. **Access to a ledger is authority over it.** Whoever can write can bless,
   and a pushed blessing that supersedes the head moves every puller's
   reference; the head bundle itself is adopted, never appraised, since
   there is nothing to judge it against. When a blessing is appraised, and
   against what, is policy (section 10).
5. **Pull is trust in the source's blessings.** Pulling a protocol's chain
   adopts them; the pulled non-head bundles are still appraised locally.
6. **Clocks and versions are self-reported.** `created_at` and
   `tool_version` come from the writer.

### Open structural checks

- *Closed 2026-12-15:* the evidence type is recomputed by
  copland-evidence-tools' `TypeCheck` at publish and on merge. Building it
  showed the appraisal term was ill-typed: `tc_extend_in_none` requires an
  EXTEND/InNone ASP (`generate_nonce`, every `prov:*`) to receive empty
  evidence, and the appraiser's nonce block sat after `APPR`. The CVM's
  `eval` has no such rule, so the CVM had run it. The term is now
  `lseq (bseq right_path (prov (asp generate_nonce)) (bseq both_paths (asp hashevidence) APPR)) SIG`:
  the nonce block beside the appraisal on the empty path. The `eval` /
  `typeof` disagreement is noted for copland-spec (section 10).
  Since the CVM runs ill-typed terms, the ledger types the wrapped term
  before every measurement run (`check_term_typed`): an ill-typed protocol
  term is refused with its reason and no run is spent. HAMR's
  `bseq both_paths` chains all type; an `lseq` of InNone ASPs does not.
- **The already-judged skip reads a label.** `appraise_locally` skips a
  measurement when an appraisal of it carries this host's `appraiser_id`. A
  pusher who labels an appraisal with the receiving host's id suppresses the
  host's own appraisal. By the position above, the label is only a key
  selector: the skip is sound once the appraisal's signature verifies under
  the host's own key, and until then it rests on key management. *Interim:*
  key the skip on an appraisal written in one of the ledger's own
  transactions, which a pusher cannot supply.

### Deferred as policy or orthogonal (section 10)

- **Key management.** A key per host, hardware-held where available
  (`sig_tpm` is named in `SIG_ASPS` and not built), public keys enrolled in
  the ledger, and `sig_appr` selecting the key by the record's label. This is
  what makes the labels mean something; the ledger's design does not change.
- **Appraisal policy.** Which companion ASPs an appraiser must use, whether
  an appraiser's whole CVM input configuration must be a blessed one, and
  when a blessing itself is appraised. The evidence to decide these is
  already recorded in every appraisal's `prov` block.
- **Verifier-chosen nonce.** Section 14 makes the nonce a requester
  challenge with the ledger host as requester; a remote relying party
  supplying it is the same design with another issuer, deferred.
- **An anchor for a first-time reader of the git ledger.** Publish the head
  hash out of band and protect the branch against force-push.

### What this means for the scenario

Within a deployment that controls its hosts, the flow is sound: a site's
measurement reaches the central ledger exactly once and unaltered, the
central ledger checks that the pushed record is what its package says,
re-reads the site's verdict, and judges the measurement for itself against
its own reference. What the flow does not do is tell an honest site from a
dishonest one: that is key management, and the labels are already in place
for it. The two structural checks above are the next build; both are small.

## 14. Nonces as requester challenges (decided 2026-12-16)

The nonce is Copland's `nonce_evt`, issued by the requester as initial
evidence. Nonce generation stays outside the CVM. Design only; nothing
here is built. Will's answers to the two type-system questions
(2026-12-16, `docs/notes/typesys_questions_for_will.md`) are folded in.

### Decisions

- **The requester issues the nonce.** cvm-ledger draws 32 bytes from its
  CSPRNG, packages them as the request's EVIDENCE, RawEv the bytes and
  EvidenceT `nonce_evt n`, and invokes the CVM. The CVM answers the
  challenge: `sig` signs over the slot and `prov:input:evidence` digests it.
  A remote challenger later is the same design with another party drawing
  the bytes; deferred.
- **The measurement term is `lseq (bseq left_path (asp nonce_hold) (prov M)) SIG`.**
  One `SIG` over the whole bundle. The nonce goes left into `nonce_hold`,
  a `ledger-asps` ASP declared `EXTEND 1 InAll` whose output is a fixed
  marker and whose companion is the always-pass `magic_appr`; it retains
  the nonce beneath its slot. `prov M` runs on the empty right side, so no
  measurement ASP receives the nonce, and `SIG` signs the nonce alongside
  the measurements. `nonce_hold` exists only because the term language has
  no identity phrase; it is `CPY` as a process. Cost: one slot and one
  companion row per package. *Decided 2026-12-16:* proceed with
  `nonce_hold`; re-evaluate restoring `CPY` to Copland later, which would
  remove the slot, the binary and the manifest entry with no other change
  to this design. No `generate_nonce` event. The package's key is the
  nonce bytes. Confirmed with the rebuilt `TypeCheck` on the l1a protocol:
  this term types over `nonce_evt 1` to
  `sig (split (nonce_hold (nonce_evt 1)) (prov-stack … M))`; the naive
  `lseq (prov M) SIG` over the same input is refused.
- **The appraisal input is `split (nonce_evt k) judged`**, the appraiser's
  fresh challenge beside the judged package, RawEv the nonce followed by
  the judged bytes. The term is `lseq (bseq both_paths (asp hashevidence) APPR) SIG`
  with no nonce block. `hashevidence` now binds the appraiser's challenge
  as well as the judged package; the merge check compares against both.
- **Nonce goldens live in the context.** `GlobalContext` gains
  `nonce_args : Map N_ID ASP_ARGS`. APPR on `nonce_evt n` looks up `n` and
  emits `check_nonce` with those args, exactly as it hands a judged event's
  args to its companion; a nonce with no entry is ill-typed for APPR, so a
  missing golden is refused by `TypeCheck` before a run. This is the nonce
  analogue of injected `golden_b64`: a `nonce_evt` has no args in the type,
  so the context is the carrier. Measurement sessions carry an empty map;
  appraisal sessions carry exactly two entries (below).
- **`check_nonce` does both.** Well-formedness (32 bytes, not all zero),
  for a nonce from an untrusted source, and equality with `golden_b64`,
  which binds the appraisal to the challenge it was meant to answer. A
  ledger ASP in asp-libs with `nonce_appr`'s body under the spec's name.
  Its type is fixed by the spec as `EXTEND 1` (Will, 2026-12-16: the
  hard-coded REPLACE in `tc_appr_nonce` changes to EXTEND 1; clients do not
  get to choose a type for a built-in appraisal ASP), which agrees with the
  CVM's `well_formed_context`. Sessions declare it so. EXTEND is what lets
  the appraiser's nonce survive APPR as the appraisal's key; under REPLACE
  it would exist only inside the `hashevidence` digest.
- **Nonce ids.** A fresh nonce takes the id one above the highest present
  in the input evidence it sits beside: a measurement takes 1, its
  appraisal 2, a re-appraisal 3. Branching copies a nonce under its one id,
  which is the same nonce seen twice, not a clash. The id is stored on the
  record beside the key. Ids are labels to the type system; the ledger
  enforces their discipline (below).
- **Retired.** `generate_nonce`, `nonce_appr`, `APPRAISER_NONCE_ARGS`, the
  nonce entries of `LEDGER_ASP_TYPES`, and the nonce-finding half of
  `describe_package`; the span layout stays for goldens and the APPR
  branch. `bid = nonce bytes (hex)`; the sha256 derivation bought nothing.

### What the appraisal session says

The ledger builds an appraisal session from the judged bundle's archived
session plus `nonce_args = { n_m: {golden_b64: key(judged), asp_targid: "nonce_<n_m>"},
k: {golden_b64: this nonce, asp_targid: "nonce_<k>"} }`, where `n_m` is the
judged nonce's id and `k = n_m + 1`. The `asp_targid` lets the components
table label the two `check_nonce` rows like every other row.

### What check_nonce means in each position

| Position | Issued by | Compared to | Content of the comparison |
|---|---|---|---|
| judged nonce, host judging its own run | this host, earlier | the record key | confirms, in signed evidence, which challenge the appraisal answers |
| judged nonce, host judging a pushed run | the pusher | the record key | binding to key; no freshness, the receiver issued no challenge |
| the appraiser's own nonce | this host, this run | the value just drawn | none; a self-check that costs nothing and keeps one semantics |
| a remote verifier's nonce (deferred) | the verifier | its recorded challenge | the replay check: evidence arrived by an untrusted channel |

Until a remote challenger exists every comparison is a confirmation. The
design records this so no reader takes a passing `check_nonce` row for a
freshness result.

### Extraction and audit

- **The key is extracted by a verified tool.** A copland-evidence-tools
  action (name open; `NonceOf`) takes the package, session and nonce id and
  returns the slot's bytes, correct against `evt_stack_denotation`. The
  ledger calls it for the key as it calls `TypeCheck` for the type.
- **Nonce ids are consistent.** At publish and on merge, every `nonce_evt`
  is extracted with its bytes; a package in which one id maps to two
  different values is refused. This is what makes "golden for id n"
  well-defined. The record's stored id must be the highest in the package.
- **The goldens are the right ones.** On merge, an appraisal session's
  `nonce_args` must be exactly the judged record's key under the judged id
  and this record's key under its own id, both as the receiving ledger
  derived them by extraction. Missing, extra or different entries are
  refused. This turns `check_nonce`'s verdict from the pusher's assertion
  into a claim checked against keys the auditor computed.
- **The arguments came from the session.** `TypeCheck` recomputes the
  EvidenceT, and under this design `typeof` emits the `check_nonce` args
  from the context, so a package whose args disagree with its archived
  session already fails the type check.
- **The session is the one signed over.** The appraiser's
  `prov:input:session` slot is the canonical digest of its session. The
  ledger does not yet compare that slot to the archived session's digest;
  this design needs that check (and so does section 13's "archived term is
  the one that ran"). Recompute the four `prov:input` digests from the
  archived manifest, session, term and evidence and compare to the signed
  slots, at publish and on merge.

### Changes outside cvm-ledger

| Repo | Change |
|---|---|
| copland-spec | `GlobalContext.nonce_args` and its codec; `appr_procedure'` and the event list look up the args; `tc_appr_nonce` takes the lookup as a premise and its hard-coded `check_nonce` type becomes `EXTEND 1` (still fixed, not client-chosen); the five inversion sites and the decision procedure follow. `Appraisal.v` is unchanged. |
| cvm | one line in `invoke_APPR'`: look up, then `invoke_ASP` with the found args. `cvm_evidence_type` holds since `eval` reads the same context. |
| copland-evidence-tools | the codec via the spec; `NonceOf`. |
| copland-manifest-tools | nothing; it already adds `check_nonce` for a nonce. |
| asp-libs | `check_nonce` and `nonce_hold` in the `ledger-asps` set. |
| cvm-ledger | request shapes, `nonce_args` construction, key by extraction, the three audit checks, `prov:input` digest check, fixtures re-recorded. |

### typeof versus eval: settled

Will (2026-12-16): the gap is intentional. The CVM is the permissive
runtime and runs more phrases than `TypeCheck` admits; `typeof` is the
discipline, and it is not enforced by the CVM. Two consequences for the
ledger. Every phrase the ledger writes must type-check, enforced by the
ledger's own pre-run `check_term_typed`, which stays. And the measurement
phrase is shaped so the nonce reaches no measurement ASP (above): with
the nonce held on `nonce_hold`'s side and `prov M` on the empty side,
HAMR's `bseq both_paths` chains of InNone ASPs type exactly as they do
today.
`tc_extend_in_none` is not relaxed and no session declares a measurement
ASP InAll. The `typeof`-implies-`eval` soundness theorem remains a
nice-to-have, not asked for.

### Order

copland-spec (`nonce_args`, `tc_appr_nonce` to EXTEND 1), cvm, evidence-tools
`NonceOf`, asp-libs `check_nonce` and `nonce_hold`, then the ledger in one
change with every fixture re-recorded.

Landed locally 2026-12-16 (unpushed): copland-spec `4c0eef9` and cvm
`d5a8e94`. The session JSON key is `Nonce_Args`; a session without it reads as
an empty map, so APPR over a nonce is ill-typed until the requester fills it.
APPR over `nonce_evt 1` was confirmed with TypeCheck to type only when
`Nonce_Args` holds id 1 and `check_nonce` is `EXTEND 1`.
