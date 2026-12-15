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
```

| Verb | Act | Ledger writes |
|---|---|---|
| `measure` | wrap the protocol's term as `lseq(prov(bseq(generate_nonce, M)), SIG)`, run the CVM, publish | `bundle/<bid>` |
| `publish` | publish a bundle-dir measured elsewhere; same package gives the same bid; a duplicate is refused | `bundle/<bid>`, or for an appraisal bundle-dir `bundle/<abid>` + `judged_by` |
| `bless` | mark a bundle as the reference for its protocol | `blessing/<bid>` |
| `appraise` | judge a bundle against the reference; print per-key verdicts | `bundle/<abid>`, `judged_by/<bid>/<abid>`, one transaction |
| `attest` | `measure` then `appraise`; measurement published first so a failed appraisal leaves it with `error` set | both |
| `provision` | `measure` then `bless`; no guard on tree or commit | both |
| `show` | print the record, its verdict if an appraisal, and its provenance view | none |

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

Reference selection: `--against`, else the latest `blessing` of the judged
bundle's protocol, else refuse. There is no auto-reference fallback.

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
`judged_by/<bid>/<abid>`. The envelope and bundle fields are pybb-ledger
v4's with these changes: `pybb_version` becomes `tool_version`; role is
`measurement | appraisal`; `shape` and `provision` are removed; `mirror` and
`restore` records are not written. Fresh database; existing pybb fixtures
and recordings are re-recorded, not migrated.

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
- A `mirror` verb for the git evidence repository.

## 11. Risks

- Deriving every golden from the reference assumes each appraiser compares
  its slot against `golden_b64` bytes. `model_slices_appr` and
  `goldenbytes_appr` do; any appraiser that reads a golden from a file or
  from `asp_args` another way will need the reference slot written there
  instead. Checked in step 3 against the ASPs the isolette tiers use.
- The `blessing` record today is per writer. "Latest blessing of the
  protocol" must say whether it means this writer's or any writer's. Default:
  any writer's, since the blessing key is the installation's.
- Re-recording fixtures needs the `ledger-asps` asp-libs branch and CVM
  `feature/copland-provenance` or their merged successors; pin them in the
  README when step 2 lands.
