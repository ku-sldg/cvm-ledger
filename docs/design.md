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

**Appraisal happens only inside the CVM** (decided 2026-12-17). Every
judgement of evidence against an expectation is an `APPR` companion run by
the CVM and read back through the verified summary. The ledger archives,
checks that what it archived is what a package's signed bytes say (hashes
of its own blobs, slot layout, the issued nonce), and refuses what does not
fit; it never compares a measured value to a golden itself, not even a
digest it could recompute. Producing a golden is not appraisal: copying a
signed slot of the reference, or having the verified tool digest a document
(section 15), is how the ledger states an expectation; the CVM judges it.

Dependencies: Python 3.11, pydantic, immudb-py, the built `cvm`, the ASP
binaries, and copland-evidence-tools for the verified per-target summary and
the evidence-type check (its `TypeCheck` action; branch
`feature/typecheck-prov-elab`, which merges the `prov:*` context before
typing; `prov` is a surface form the spec's Term decoder elaborates, so the
tool and the CVM see the same core term).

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
| `measure` | draw a nonce, wrap the protocol's term as `lseq (bseq left_path cpy (prov M)) SIG` over `nonce_evt 1`, run the CVM, publish (section 14) | `bundle/<bid>` |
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

Signing: every bundle is signed and keyed by the nonce its request issued,
by convention (decided 2026-12-15; the earlier assurance levels, minimum
and per-protocol exceptions are gone). The layout refuses a package without
a signature and the verified extractor one without the nonce slot, so no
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
Changed 2026-12-16 (section 14): `bid` is the hex of the 32-byte nonce the
request issued (was its sha256) and the bundle's `nonce` field is gone, the
bid being the nonce; `inputs[].binding_hash` is the digest of the
appraisal's nonce followed by the judged bundle's RawEv bytes.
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

- *Done locally 2026-12-16:* the nonce redesign (section 14) and `CPY`,
  across copland-spec, cvm, copland-manifest-tools, copland-evidence-tools,
  asp-libs and this ledger.
- *Superseded 2026-12-18 by section 15:* the canonical-digest printer is
  copland-evidence-tools' `ProvDigest` action, used only to produce goldens
  for the `prov:input` companions. The CVM digests
  `to_string (JSON_canonicalize (to_JSON x))` of the *parsed* input, which
  re-serializes defaults (`Nonce_Args: {}`), so Python's canonical JSON
  does not reproduce it; the tool runs the spec's own definition.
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
  the archived session gives the RawEv hash and count, response hash,
  signature slot and role, and `NonceSlot` the bid; each must equal the
  record's field, or the merge stops naming the bundle. For an appraisal the `hashevidence` binding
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
  the signature, `check_nonce` both nonce slots against the session's
  `Nonce_Args`, `goldenbytes_appr` every measured and `prov` slot against
  the reference. A site's pushed appraisal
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
  the nonce block beside the appraisal on the empty path (superseded by
  section 14's `lseq (bseq both_paths (asp hashevidence) APPR) SIG` over
  `split (nonce_evt 2) judged`). The `eval` / `typeof` disagreement is
  noted for copland-spec (section 10).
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
evidence. Nonce generation stays outside the CVM. Will's answers to the two
type-system questions (2026-12-16, `docs/notes/typesys_questions_for_will.md`)
are folded in. Revised 2026-12-16: `CPY` returns to Copland in place of
`nonce_hold`, nonce ids are static labels with no ledger-level management,
and extraction reads the convention slot rather than walking the package.

### Decisions

- **The requester issues the nonce.** cvm-ledger draws 32 bytes from its
  CSPRNG, packages them as the request's EVIDENCE, RawEv the bytes and
  EvidenceT `nonce_evt 1`, and invokes the CVM. The CVM answers the
  challenge: `sig` signs over the slot and `prov:input:evidence` digests it.
  A remote challenger later is the same design with another party drawing
  the bytes; deferred.
- **The measurement term is `lseq (bseq left_path cpy (prov M)) SIG`.**
  One `SIG` over the whole bundle. The nonce goes left into `cpy`, the
  identity phrase restored to Copland (an `ASP` constructor whose `eval` is
  the identity and whose `typeof` leaves the type unchanged), so it stays
  in the package untouched. `prov M` runs on the empty right side, so no
  measurement ASP receives the nonce, and `SIG` signs the nonce alongside
  the measurements. The package types to
  `sig (split (nonce_evt 1) (prov-stack … M))`; the naive `lseq (prov M) SIG`
  over the same input is refused by `TypeCheck`. `cpy` replaces the
  `nonce_hold` ASP considered first: no slot, no binary, no companion, no
  manifest entry. No `generate_nonce` event. The package's key is the nonce
  bytes.
- **The appraisal input is `split (nonce_evt 2) judged`**, the appraiser's
  fresh challenge beside the judged package, RawEv the nonce followed by
  the judged bytes. The term is
  `lseq (bseq both_paths (prov (asp hashevidence)) APPR) SIG` with no nonce
  block. `hashevidence` binds the appraiser's challenge as well as the
  judged package, and `prov` around it puts the appraiser's own provenance
  into the signed bytes: executor and version, the digests of the four
  inputs it ran with (its manifest, its session including `Nonce_Args`,
  its term, and the challenge beside the judged package with the goldens
  injected), and the digest of the `hashevidence` binary. Without it the
  appraisal's goldens, session and term would rest on the archive alone,
  while section 13 relies on the appraiser's block recording its inputs
  (the first cut of this section dropped the block; restored 2026-12-17).
  The package types to `sig (split P (split (check_nonce (nonce_evt 2)) (appr judged)))`
  where `P` is the provenance block over the binding: in RawEv order
  `self`, `version`, the four `input:*` digests, `prov:asp hashevidence`,
  the digest; confirmed with `TypeCheck` (28 slots on `l1a`, the nonce at
  slot 10). `prov` over the whole `bseq` types to the same slots but nests
  the binding under the stack's split, so the block sits on the left.
- **Nonce goldens live in the context.** `GlobalContext` gains
  `nonce_args : Map N_ID ASP_ARGS`. APPR on `nonce_evt n` looks up `n` and
  emits `check_nonce` with those args, exactly as it hands a judged event's
  args to its companion; a nonce with no entry is ill-typed for APPR, so a
  missing golden is refused by `TypeCheck` before a run. This is the nonce
  analogue of injected `golden_b64`: a `nonce_evt` has no args in the type,
  so the context is the carrier. Measurement sessions carry no map;
  appraisal sessions carry exactly two entries (below).
- **`check_nonce` does both.** Well-formedness (32 bytes, not all zero),
  for a nonce from an untrusted source, and equality with `golden_b64`,
  which binds the appraisal to the challenge it was meant to answer. A
  ledger ASP in asp-libs with `nonce_appr`'s body under the spec's name
  (making it internal to the CVM like `prov:*` was considered and declined
  2026-12-16: it stays an ordinary manifest-listed ASP).
  Its type is fixed by the spec as `EXTEND 1` (Will, 2026-12-16: the
  hard-coded REPLACE in `tc_appr_nonce` changes to EXTEND 1; clients do not
  get to choose a type for a built-in appraisal ASP), which agrees with the
  CVM's `well_formed_context`. Sessions declare it so. EXTEND is what lets
  the appraiser's nonce survive APPR as the appraisal's key; under REPLACE
  it would exist only inside the `hashevidence` digest.
- **Nonce ids are static labels.** An id's only job is to let
  `appr_procedure` pick the golden for a nonce position out of `nonce_args`
  inside one CVM request. It carries no cryptographic content and means
  nothing outside the request that defined it. The shapes fix the ids by
  convention: a measurement is `nonce_evt 1`, an appraisal is
  `split (nonce_evt 2) judged`, and `judged` carries its own `nonce_evt 1`.
  The two positions need distinct ids only so they can have different
  goldens. Nothing is allocated, stored or audited; the ledger's checks are
  about bytes.
- **Retired.** `generate_nonce`, `nonce_appr`, `APPRAISER_NONCE_ARGS`, the
  nonce entries of `LEDGER_ASP_TYPES`, and the nonce-finding and layout
  halves of `describe_package`; the span layout stays for goldens and the
  APPR branch. `bid = nonce bytes (hex)`; the sha256 derivation bought nothing.

### What the appraisal session says

The ledger builds an appraisal session from the judged bundle's archived
session plus `nonce_args = { 1: {golden_b64: key(judged), asp_targid: "nonce_1"},
2: {golden_b64: this nonce, asp_targid: "nonce_2"} }`. The `asp_targid`
lets the components table label the two `check_nonce` rows like every
other row.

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

### Extraction

`NonceSlot` is a copland-evidence-tools action, the verified replacement for
the nonce-finding half of `describe_package`. It takes the archived session
and the package (EvidenceT with RawEv), merges the prov fragment into the
context as the CVM did at intake, and returns the bytes in the convention
nonce slot, with the id read from the type for convenience. No term, no id
in the request. It is not a general walk over every evidence shape; a
package of any other shape is refused, which is already the ledger's stance.

Before answering it checks that the package has a denotation at its raw
length (the spec's `evt_stack_denotation_size`), that the normalized type is
one of the two convention shapes, and that the session types `sig` and
`check_nonce` as EXTEND 1. Those entries fix the slot positions:

| Package | Normalized type | Raw layout | Nonce slot |
|---|---|---|---|
| measurement | `sig (split (nonce_evt n) X)` | sig, nonce, X… | 1 |
| appraisal | `sig (split L (split (check_nonce (nonce_evt k)) Y))` | sig, L…, verdict, nonce, … | 2 + \|L\| |

`L` is the appraisal's left branch, the provenance block over the binding
digest; the extractor does not walk it, it takes its size `|L|` from the
denotation (`evt_stack_denotation_size`), so a change to the block moves
the slot without touching the extractor. (Until 2026-12-17 the left branch
was pinned to a bare REPLACE-1 digest and the slot to 3.)

What is verified: two lemmas in copland-spec, one per shape, that under the
denotation and those session entries the raw evidence decomposes as
`sig :: nonce :: rest` or `sig :: l ++ verdict :: nonce :: rest` with
`length l` the denotation of `L`. The extractor returns the slot the lemmas
name, so "these bytes are the signed nonce" rests on the spec's denotation
relation, not on Python slot arithmetic. Since no ASP produces a `nonce_evt` type, every nonce in a
package is initial evidence, and with pinned shapes each position is one
nonce; there is no second occurrence to reconcile. A third package
convention would get a third shape and lemma; the general slot-labelling
walk stays available as a later upgrade, and would then also replace the
Python span layout with a verified one.

### Uses of extraction

Three, all "turn a signed package into a ledger key". Everything else works
from keys the ledger already holds.

1. **Key derivation at publish.** `publish` runs `NonceSlot` on the package in
   the bundle dir and uses the returned bytes as the record key: every path
   that ends in a push (`measure`, `provision`, `attest`, `publish` of a
   bundle measured elsewhere). For an appraisal bundle the same call
   returns the appraiser's own nonce, which keys the appraisal record. The
   shape refusal is the "signed and nonced" layout check.
2. **Judged key when the judged is not yet a record.** The appraiser fills
   `nonce_args` before it runs: id 1 the judged key, id 2 the nonce it just
   drew. When the judged is a bid the key comes from the ledger. When it is
   a bundle dir (`appraise <bundle-dir>`, `attest --no-publish`, both still
   deferred) the key is extracted from that local package.
3. **Audit on merge.** `pull` and `push` replay the source's records through
   `check_bundle`. For each measurement record the receiving ledger reruns
   `NonceSlot` on the pushed package and refuses a record whose key differs.
   For each appraisal record it does the same for the appraisal key, then
   checks that the archived session's `nonce_args` is exactly
   `{1: judged record key, 2: appraisal key}`, both keys as it derived them
   itself. Missing, extra or different entries are refused. `TypeCheck`
   runs alongside: `typeof` emits the `check_nonce` args from the context,
   so a package whose args disagree with its archived session fails the
   type check. Together these turn the pushed `check_nonce` verdict into a
   claim checked against keys the auditor computed.

Not used by: the appraisal run itself (the ledger drew the nonce and holds
the judged key), `bless`, `show`, `backup`, the post-merge local appraisal
(its judged key is the record key use 3 just verified), and
`measure --no-publish` (the key is computed at publish). Comparing the
archived request's initial nonce to the extracted slot would add nothing to
the key definition, which is the signed bytes; left out.

Not nonce-specific: **the session is the one signed over.** The
appraiser's `prov:input:session` slot (present again since the appraisal
term carries `prov`) is the canonical digest of its session. For a judged
measurement, section 15 ties each `input:*` slot to a chosen document
inside the appraisal run. For a stored appraisal package nothing yet ties
its own four slots to its archived inputs; an audit run of the same form
would, and is not built.

### Changes outside cvm-ledger

| Repo | Change |
|---|---|
| copland-spec | `GlobalContext.nonce_args` and its codec; `appr_procedure'` and the event list look up the args; `tc_appr_nonce` takes the lookup as a premise and its hard-coded `check_nonce` type is `EXTEND 1` (landed, `4c0eef9`). `CPY` restored: `ASP` constructor, identity `eval`, `tc_cpy`, events, JSON codec. `Nonce_Extract.v`: `nonce_slot` and the two shape lemmas; the appraisal shape takes the left branch's size from the denotation (2026-12-17). |
| cvm | `invoke_APPR'` looks up the args (landed, `d5a8e94`). `CPY` in ASP dispatch, evidence unchanged. |
| copland-evidence-tools | the codecs via the spec; `NonceSlot`. |
| copland-manifest-tools | nothing; it already adds `check_nonce` for a nonce. |
| asp-libs | `check_nonce` in the `ledger-asps` set. |
| cvm-ledger | request shapes, `nonce_args` construction, key by extraction, the merge audit, `prov:input` digest check, fixtures re-recorded. |

### typeof versus eval: settled

Will (2026-12-16): the gap is intentional. The CVM is the permissive
runtime and runs more phrases than `TypeCheck` admits; `typeof` is the
discipline, and it is not enforced by the CVM. Two consequences for the
ledger. Every phrase the ledger writes must type-check, enforced by the
ledger's own pre-run `check_term_typed`, which stays. And the measurement
phrase is shaped so the nonce reaches no measurement ASP (above): with
the nonce held on `cpy`'s side and `prov M` on the empty side, HAMR's
`bseq both_paths` chains of InNone ASPs type exactly as they do today.
`tc_extend_in_none` is not relaxed and no session declares a measurement
ASP InAll. The `typeof`-implies-`eval` soundness theorem remains a
nice-to-have, not asked for.

### Order

copland-spec `nonce_args` and cvm lookup (landed 2026-12-16, unpushed:
`4c0eef9`, `d5a8e94`; the session key is `Nonce_Args`, absent reads as an
empty map, and APPR over `nonce_evt 1` was confirmed with `TypeCheck` to
type only when the map holds id 1 and `check_nonce` is `EXTEND 1`); `CPY`
in copland-spec, copland-manifest-tools and cvm (landed 2026-12-16,
unpushed: `229a002`, `275595e`, `c05132c`; JSON `"ASP_CONSTRUCTOR": "CPY"`,
`events_size` 0, no trace event, no manifest entry; the measurement term
above was confirmed with `TypeCheck` to type to
`sig (split (nonce_evt 1) (prov-stack … hashfile))`, the naive term
refused); `NonceSlot` (landed 2026-12-16, unpushed: copland-spec `a926bd5`
`theories/Nonce_Extract.v` with `nonce_slot`, `measurement_nonce_slot`,
`appraisal_nonce_slot` and `nonce_slot_sound`; copland-evidence-tools
`7516a08`, request `{ACTION: "NonceSlot", ATTESTATION_SESSION, EVIDENCE}`,
payload `{ "id": n, "value": { "RawEv": [bytes] } }`, cram tests for both
shapes and both refusals); asp-libs `check_nonce` (landed 2026-12-16,
unpushed: `73839f3`; args `golden_b64` required and `asp_targid` optional,
verdict empty for pass, 32-byte length then byte equality, the all-zero test
dropped as redundant with the compare; `generate_nonce` and `nonce_appr`
deleted); the ledger (landed 2026-12-16 in one change: `runs.draw_nonce`,
`nonce_evidence`, `CPY`, `appraisal_evidence` / `appraisal_session` /
`nonce_args`, `Summarizer.nonce_slot` and `nonce_key`, bid = nonce hex,
`check_appraisal_inputs` shared by publish and merge, `check_nonce` a
built-in companion in the layout, `NonceInfo` / `derive_bid` and the nonce
half of `describe_package` gone; 96 tests green including the five
real-CVM smoke tests; the repo holds no recorded ledgers, so nothing else
was re-recorded); appraisal `prov` restored 2026-12-17 (copland-spec
`Nonce_Extract.v` appraisal shape generalized, copland-evidence-tools cram
test re-recorded, ledger `appraisal_term` and its synthetic shapes).

### Found while landing the ledger

- **`input:evidence` is per-run.** The CVM's `prov:input evidence` digests
  the request evidence, which now carries the nonce, so the reference's
  value can never match. The ledger gives that one slot the judged
  package's own value as its golden (`PER_RUN_INPUTS`; the CVM judges every
  event) and leaves it out of `golden_provenance.targets`. Its real check,
  the archived request's digest against the signed slot, is section 15:
  the verified tool digests the archived request evidence and the CVM
  judges the slot against it. Mapping `prov:input` to `magic_appr` and
  checking the archived blobs in the ledger instead was considered and
  declined: that would be appraisal outside the CVM (section 1).
- **The appraisal package had no provenance.** The first cut of the
  appraisal term here had no `prov`, so the appraiser's inputs (session
  with `Nonce_Args`, goldens, manifest, term) and the meaning of its
  verdict bytes were archived but not signed, contrary to what section 13
  assumes of an appraisal. Fixed 2026-12-17 by `prov (asp hashevidence)`
  in the term (decision above); the extractor's appraisal shape was
  generalized to take the left branch's size from the denotation.
- **ASP args compare structurally.** The type checker inside `APPSUMM`
  equates the package's `check_nonce` args with `check_nonce_params
  (Nonce_Args ![ n ])` as JSON objects, key order included. The ledger
  archives inputs in canonical key order, so a session sent in another
  order makes the archived appraisal fail its merge-time summary. Sessions
  are now sent in canonical order (`runs.canonical_order`), so the CVM
  copies the args into the package in the order the archive holds. Noted
  for Will: object equality in the type system should be modulo
  canonicalization.

## 15. Input goldens from the verified tool (decided 2026-12-18)

A `prov:input` golden is the canonical digest, computed by
copland-evidence-tools from the spec's own `canonical_string`, of a
document the ledger chooses. The ledger never computes a digest and never
copies one from a reference package; it chooses the document, and the
choice fixes what a pass means. The comparison is `goldenbytes_appr`
inside the appraising CVM, unchanged.

| Slot | Document handed to the tool | A pass means |
|---|---|---|
| `input:manifest` | the reference bundle's archived manifest | the attester ran the blessed manifest |
| `input:session` | the reference bundle's archived session | the attester ran the blessed session |
| `input:term` | the reference bundle's archived term, as sent | the attester ran the blessed term |
| `input:evidence` | the judged bundle's archived request evidence | the attester's input evidence was the issued nonce, as archived |

The first three are the configuration check, judged against documents
rather than against digests copied from the reference's slots (the result
is the same bytes when the reference is honest, and a stated expectation
when it is not). The fourth replaces the self-golden of section 14: its
golden is derived from the archived request, not read from the slot it
judges, so `PER_RUN_INPUTS` and the exclusion from
`golden_provenance.targets` go. `golden_provenance` gains a second entry
for it, `source: request`, `ref: bundle/<judged bid>`.

Why not route the documents through the CVM (cvm `docs/prov_design.md`
section 8b, the derived form of initial evidence): that is the better
signed record, since the appraiser then signs the documents it judged
against rather than their digests, but it changes the request shape, the
`prov` grammar and intake, and `TypeCheck` would have to derive the same
way. Considered 2026-12-18 and set aside to keep the core interface fixed;
the tool route needs no change to cvm beyond importing the shared
definition.

Trust: the tool is the binary the ledger already relies on for the
evidence type and the nonce slot, extracted from the same Rocq definitions
the CVM runs (`canonical_string` in rocq-json `JSON_Canonical.v`, used by
both). The hashing is the CVM's own CakeML FFI, built into the tool
from the same stub sources. The appraiser's signed `prov:input evidence`
covers the goldens it judged against, since they ride in the evidence
type; an auditor recomputes them from the archived documents with the
tool. The acid test is the real-CVM smoke run: every `input:*` component
passes only if the tool's digest of a document equals the slot the CVM
wrote for it.

Changes: copland-spec `canonical_string`; cvm `Prov.v` imports it (no
behaviour change); copland-evidence-tools depends on manifest-tools (the
`Manifest` type), adds `digest_string` with the CVM's hash stubs, and the
`ProvDigest` action; the ledger adds `Summarizer.prov_digests`, builds the
four input goldens from the chosen documents in `appraise`, recomputes
them on merge and requires the archived appraisal request to carry them.

Open: an audit run over a stored appraisal package (its four inputs are
archived too) would tie the appraiser's own slots to its archive the same
way; and a link to an earlier attestation in the issued evidence (a
blessing bid beside the nonce) would make `input:evidence` carry the
reference the run was provisioned against. Neither is built.
