# The isolette example: cvm-ledger in the HAMR workflow

The SysML v2 isolette (INSPECTA-models) attested through an artifact
ontology. The scenes run on `artifacts.yaml` here, the earlier per-project
form of the declarations; the current design splits it into the
per-release specification in `../hamr/` and `instance.yaml`. The design is
[docs/artifact_ontology.md](../../docs/artifact_ontology.md), and
[docs/lifecycle_attestation_summary.md](../../docs/lifecycle_attestation_summary.md)
is the short version. Everything runs on one machine against a file-backend
ledger under `ledger/`, with the real CVM, the real ASPs and the real HAMR.

```bash
./run.sh            # all eight scenes, from an empty ledger (about three minutes)
./run.sh 6          # one scene; the ledger and bids.txt persist between runs
```

## The files

| File | What it is |
|---|---|
| `artifacts.yaml` | the per-project declarations the example runs on: the earlier form, superseded in design |
| `instance.yaml` | the isolette's instance file under the current design: its components and the instances of each kind of `../hamr/`. A draft nothing reads yet |
| `../hamr/` | the specification of a HAMR release: kinds, protocol templates, judgment templates, workflow. Drafts nothing reads yet |
| `make_protocols.py` | writes `protocols/`, one directory per chain; a hand-written stand-in for the compiler |
| `run.sh` | the scenes |
| `provenance.py`, `slot.py` | print an appraisal's golden sources; print one slot of a stored bundle |

Paths are this machine's: `~/Claude_workspace` (`CVM_WS`), the July 2026
Sireum in `~/Applications/Sireum` (`ISOLETTE_SIREUM_HOME`; the April build in
`~/Sireum-dev` cannot parse the model), `~/Claude_workspace/sysml-aadl-libraries`.
Regenerate the protocols after moving anything.

## The protocols and their chains

Each directory's `meta.json` gives its chain id and names `artifacts.yaml`.
A measurement archives the ontology; its appraisal reads every target's
golden from the chain the ontology names for that artifact.

| Chain | Targets | Blessed by |
|---|---|---|
| `bless/SysModel/<File>.sysml` ×11 | the file, whole bytes | the administrator |
| `bless/SysLib/hamr-aadl` | the 17 library files | the administrator |
| `bless/Tool/hamr` | the Sireum jar | the administrator |
| `promote/hamr.codegen` | the 13 inputs, `hamr.codegen.result` (HAMR runs), then, recorded and not judged, `CodegenReport`, `Attestation/report`, `GenCode/rest`, `GenCode/system`, `GenCode/data` | the administrator, once its inputs are anchored and HAMR exited 0 |
| `judge/ModelWellFormed` | the 13 inputs, then `hamr.tipe.result` | the protocol author; the head pins the protocol, never a target |
| `judge/GenCodeAnchored` | the five generated artifacts | the protocol author |

Every protocol is one `bseq both_paths` chain under one signature (`lseq`
between EXTEND/InNone ASPs fails the type check). The `GenCode` file lists
come from the codegen report's `overwrittenIfExists` paths (321 files).

## The scenes

1. **The administrator blesses.** `provision` of thirteen `bless/` protocols:
   thirteen chains, one head each.
2. **A sanctioned artifact against its own chain.** `attest` passes; a line is
   appended to `Regulate.sysml` and it fails with
   `[anchoring] SysModel/Regulate.sysml`; reverted, it passes.
3. **A judgment reads thirteen chains.** `attest judge_ModelWellFormed` runs
   HAMR's type checker and anchors each input to its own `bless/` head. It
   is `accepted (result clean; anchored; protocol unblessed; stack
   unblessed)`: the claim holds over sanctioned bytes, and nobody has
   blessed the protocol that looked. With `--strict` the same run exits 1.
   The protocol author then blesses a measurement of the protocol
   (`provision`), and it reads `passed`.
4. **A model edit, then one re-bless.** With `Regulate.sysml` edited, the
   judgment fails with exactly `[anchoring] SysModel/Regulate.sysml`: the
   type checker passed, the file is unsanctioned. The administrator
   re-provisions that one chain; the judgment passes again with no act of
   its own. Before this increment, `tipe` held its own copy of the model and
   had to be re-provisioned too.
5. **The promote.** `measure promote_hamr.codegen` runs HAMR codegen in place
   under one signature (about 15 s). `appraise` then judges it before it is
   blessed: the thirteen inputs against the current heads, HAMR's exit live.
   The five outputs are measured under recording ids and judged against
   nothing. It is accepted, and only then does the driver `bless` it.
6. **Generated code anchored to the promote head.** The protocol author
   blesses `judge_GenCodeAnchored`; `attest` passes. A hand edit of a
   generated header fails with
   `[anchoring] GenCode/rest: … hash drift: types/include/sb_aadl_types.h`;
   restored, it passes.
7. **What the ledger holds.** For the two judgments' appraisals, the reading
   and one line per chain the goldens came from: fourteen blessings for
   `ModelWellFormed` (its own chain first), two for `GenCodeAnchored`.
8. **Cleanup.** The edit to `Regulate.sysml` is withdrawn from the working
   tree. Codegen leaves about 25 tracked files of the models repository
   rewritten, as a real promote does.

## What the run shows

- One judgment reads goldens from many chains, each named by the ontology,
  and the appraisal record lists them. No judgment protocol holds a sanction
  of its own, so a re-blessed model file needs no second act.
- A verdict separates what the tool found (`result`), whether it was found
  over sanctioned bytes (`anchored`), and whether the protocol and the
  binaries that looked were the blessed ones (`protocol`, `stack`). A
  developer acts on the first two; `--strict` demands all four.
- A codegen run is checked against the sanctioned inputs before it becomes
  the reference for generated code, and its record says which blessings
  those were.

## What it does not do yet

- **The compiler and the conformance checker.** `make_protocols.py` is
  hand-written, and nothing checks the directories against
  `../hamr/judgments.yaml`.
- **The current design.** The scenes bless each judgment protocol and gate the
  promote on anchored inputs; the design now blesses templates once per
  release and advances a promote on a clean exit alone (docs §10).
- **Offline judgments.** `CodegenInSync` and `Complete` are declared and not
  computed.
- **Preconditions in `bless`.** The driver, not the tool, reads the promote's
  appraisal before blessing. `../hamr/workflow.yaml` is not consulted.
- **Re-measurement after a command.** The design measures the inputs again
  after the tool has run; these protocols measure them once.
- **Parties.** Administrator, developer and protocol author are notes on
  blessings signed with the stack's one demo key.
- **Views and developer-owned code.** Contracts, woven regions and
  application code are declared and not measured.
