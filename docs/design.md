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

Signing: decided by which `sig` ASP is installed in the ASP directory, and
recorded as the verifying key's fingerprint (`committer_fp`). A laptop with
no `sig` produces unsigned bundles; the minimum-assurance setting decides
whether those may be published or used as a reference.

Configuration (environment `CVM_LEDGER_*` or a config file, never flags):
CVM binary, ASP directory, PATH prepend; ledger host, port, db, user,
password file, or a file-ledger directory (`CVM_LEDGER_DIR`); verifying key
path; minimum assurance and per-protocol exceptions; state dir (appraiser
id, immudb root state, the immudb backend's blob store).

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
  `blessing` record. `appraise` refuses a reference below the minimum
  assurance.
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
bids whose blessings this one replaces; and the `nonce_reuse` record. Fresh
database; existing fixtures and recordings are re-recorded, not migrated.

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
