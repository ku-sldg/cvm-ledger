# The isolette example: cvm-ledger in the HAMR workflow

A first integration of cvm-ledger with the HAMR development workflow, on the
SysML v2 isolette (INSPECTA-models), following
[docs/hamr_kinds_mapping.md](../../docs/hamr_kinds_mapping.md) §2 and §3. It
shows where the verbs and the evidence ledger sit in the workflow; it does not
try to be complete. Everything here runs on one machine against a file-backend
ledger under `ledger/` and uses the real CVM, the real ASPs and the real HAMR.

```bash
./run.sh            # all six scenes, from an empty ledger
./run.sh 3          # one scene; the ledger and bids.txt persist between runs
```

`make_protocols.py` writes the protocol directories under `protocols/` from the
model tree and the codegen report. Paths are this machine's: `~/Claude_workspace`
(`CVM_WS`), the July 2026 Sireum in `~/Applications/Sireum`
(`ISOLETTE_SIREUM_HOME`; the April build in `~/Sireum-dev` cannot parse the
model), and `~/Claude_workspace/sysml-aadl-libraries`. Regenerate after moving
anything.

## The protocols

| Directory | Kind (§2.1) | Targets | Measurer, companion |
|---|---|---|---|
| `model_<File>` ×11 | sanction | `SysModel/<File>.sysml`, whole bytes | `readfile`, `goldenbytes_appr` |
| `tools_HamrVersion` | sanction | `Env.HamrVersion`, the Sireum jar | `hashfile`, `goldenbytes_appr` |
| `tools_SysmlLibs` | sanction | `Env.SysmlLibs`, the 17 library files | `hashfile_many`, `hashfile_many_appr` |
| `codegen` | sanction | the 11 models and 2 tool targets, then `codegen` (HAMR runs), then `CodegenReport`, `Attestation.report`, `GenCode`, `GenCode.microkit_system`, `GenCode.data` | as above; `run_command_hamr`, `run_command_hamr_appr` |
| `gencode` | judgment | the five codegen outputs, no tool run | `hashfile`, `hashfile_many` |
| `tipe` | judgment | the 13 inputs, then `tipe` (HAMR's type checker runs) | `run_command_hamr`, `run_command_hamr_appr` |

The `GenCode` facets are the codegen report's `overwrittenIfExists` paths (177
files), with `*.system` and `*.schedule.xml` split out as `GenCode.microkit_system`
and `crates/data/` as `GenCode.data`. The 99 paths HAMR writes once and never
overwrites (`*_app.rs`, `*_user.c`, tests) are developer-owned and not targets.

**One correction to §2.3.** The term there is written
`lseq( lseq( bseq(inputs), run ), bseq(outputs) )`. Under the session types
every measurer is `EXTEND` with `EvInSig NONE`, so `lseq` would hand one
measurement's evidence to the next and the type checker refuses the term. The
protocols here are one `bseq both_paths` chain of inputs, run and outputs;
`bseq` executes its branches in order, so the sequence is the same and the
whole thing is still one signature.

## The scenes

1. **Stage 1, the administrator blesses.** `provision` of the eleven model
   protocols and the two tool protocols: fourteen blessing chains, one head each.
2. **Stage 1, a model file between blesses.** `attest model_Regulate` passes.
   A line is appended to `Regulate.sysml`; `attest` exits 1 with
   `SysModel/Regulate.sysml: goldenbytes_appr: Evidence bytes do not match golden`.
   The edit is reverted and `attest` passes again. Nothing is re-blessed.
3. **Stage 2, the promote.** `measure codegen`: under one signature the CVM
   reads the model files, digests the tools, runs
   `sireum hamr sysml codegen … -p Microkit` in place on the tree (about 15 s),
   then digests the report and the generated files. The driver reads HAMR's own
   slot from the stored bundle (`slot.py <bid> codegen`), and only on
   `exit_code 0` runs `bless`. A failed run leaves a measurement in the ledger
   and the old head in place; the first attempt of this example did exactly
   that, when the wrong Sireum answered. The first promote rewrote 25 tracked files of the
   models repository, including the woven blocks inside `*_app.rs`.
4. **Stage 2, anchoring between promotes.** `provision gencode` pins the
   judgment protocol's configuration; `attest gencode` passes. A generated
   header is edited by hand; `attest` exits 1 with
   `GenCode: hashfile_many_appr: … hash drift: types/include/sb_aadl_types.h`,
   naming the path. The file is restored and `attest` passes.
5. **Stage 4, a judgment.** `provision tipe` pins its configuration; `attest
   tipe` runs `sireum hamr sysml tipe` under the CVM and the live companion
   turns the exit code into the verdict. 37 components pass.
6. **What the ledger holds.** 46 records after a clean run. `show` on the codegen head prints
   its provenance view: the CVM's own digest and version, the digests of the
   four request documents, and one digest per ASP binary dispatched. `show` on
   the gencode appraisal prints its verdict and `golden_provenance`.

## What this run shows about cvm-ledger's place in the workflow

- The administrator's acts are `provision` (stage 1) and the promote's
  `measure`, read the slot, `bless` (stage 2). The developer's and CI's act is
  `attest`, whose exit code is the gate. Every act leaves a signed bundle keyed
  by its nonce, and every verdict is attributed to a target id from the §3
  table.
- "HAMR ran over these bytes under this tool" is one bundle: the model bytes,
  the tool digests, HAMR's exit and output, and the generated files' digests
  are slots of the same signed package, which is the measured
  `generated-from` relation of §2.3.
- The provenance block ties each bundle to the CVM binary, the configuration
  documents and the ASP binaries that produced it, so a bundle says under what
  it was made as well as what it found.

## What it does not do yet

- **Goldens from several chains.** `gencode` is judged against its own pinned
  head, whose slots happen to equal the `codegen` head's outputs because it was
  provisioned right after the promote; the mapping document wants them read
  from the `codegen` head itself. `tipe` likewise takes its model goldens from
  its own head rather than the `model_<File>` heads. `appraise --against`
  refuses a bundle of another protocol, and the `input:*` goldens would have to
  come from the protocol's own head while target goldens come from the sanction
  heads. That is §5.1 item 1, the one cvm-ledger change the workflow needs, and
  it is also what would let the `codegen` bundle be appraised against the stage 1
  heads to read "generated from model blessing X under tool blessing Y".
- **Regions.** `CodegenConfig` and `CompContracts(c)` are derived keys a
  consumer cuts from the archived model bytes; no consumer exists yet. The
  bytes are in the `SysModel/<File>.sysml` slots of every bundle that measures
  them (`slot.py <bid> SysModel/Isolette.sysml`).
- The AADL front end, the per-component `verify(c)`/`test(c)`/`build(c)`
  protocols, the manifest protocol of §2.6, and keys other than the stack's
  demo key.
