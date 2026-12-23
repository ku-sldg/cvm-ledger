# The isolette example: cvm-ledger in the HAMR workflow

The SysML v2 isolette (INSPECTA-models), attested from the specification of
a HAMR release (`../hamr/`) and this project's instance file. Nothing here
is written by hand for the isolette: a tool derives the instance file,
`cvm-ledger concretize` fills the release's templates from it, and
`cvm-ledger` checks every protocol that runs against its template. The
design is [docs/artifact_ontology.md](../../docs/artifact_ontology.md), and
[docs/lifecycle_attestation_summary.md](../../docs/lifecycle_attestation_summary.md)
is the short version. Everything runs on one machine against a file-backend
ledger under `ledger/`, with the real CVM, the real ASPs and the real HAMR.

```bash
./run.sh            # all ten scenes, from an empty ledger (about four minutes)
./run.sh 6          # one scene; the ledger and bids.txt persist between runs
```

## The files

| File | What it is |
|---|---|
| `../hamr/` | the specification: kinds, protocol templates, judgment templates, the stack's primitives, and the derive tool |
| `instance.yaml` | the isolette's instance file, written by `../hamr/tools/derive_instance.py`: eleven components, nine with Rust code, seven with contracts, 321 generated files. `run.sh` rewrites it: scene 1 from the layout alone, scene 4 from HAMR's reports |
| `protocols/` | written by `cvm-ledger concretize`; not kept in git |
| `run.sh` | the scenes |
| `provenance.py`, `slot.py`, `tweak.py` | print an appraisal's golden sources or what a reference rests on; print one slot of a stored bundle; make one edit to a file for a scene |
| `bin/sireum` | the wrapper `run_command_hamr` finds on PATH, so the tool measured is the tool run |

Paths are this machine's, given to `concretize` as root bindings:
`~/Claude_workspace/INSPECTA-models/isolette` (`ISL`), the July 2026 Sireum in
`~/Applications/Sireum` (`ISOLETTE_SIREUM_HOME`; the April build in
`~/Sireum-dev` cannot parse the model), and
`~/Claude_workspace/sysml-aadl-libraries` (`SYSML_LIBS`). The bindings are
archived with every measurement, so its arguments can be checked later on
another host.

## The protocols and their chains

Thirty-seven, once code generation has run. Each directory's `meta.json`
gives its chain id and names the archived specification.

| Chain | Targets | Its reference is moved by |
|---|---|---|
| `bless/SysModel/<File>.sysml` ×11 | the file, whole bytes | the administrator |
| `bless/SysLib/hamr-aadl` | the 17 library files | the administrator |
| `bless/Tool/hamr` | the Sireum jar | the administrator |
| `bless/Primitive/…` ×14 | the CVM, each ASP binary, the evidence tools | the administrator |
| `promote/hamr.codegen` | the 13 inputs, `hamr.codegen.result` (HAMR runs), then, recorded and not judged: HAMR's two reports and the instance file as bytes, `GenCode/system`, `GenCode/data`, `GenCode/rest`, and the seven application files HAMR weaves into, whole | nobody: `promote` advances it when HAMR exits 0 and the run conforms |
| `judge/ModelWellFormed` | the 13 inputs, then `hamr.tipe.result` | nothing: no instance of a judgment is blessed |
| `judge/GenCodeAnchored` | the three sets of generated files and the instance file | nothing |
| `judge/GumboVerusConsistent/<c>` ×7 | two views and the tool: the component's contract, read as its model file; its woven regions, read as its application file; the Sireum jar | nothing |

Every protocol is one `bseq both_paths` chain under one signature. Before
the first code generation there are twenty-nine: the instance file lists no
generated file and no component, so the promote records nothing and only the
well-formedness judgment has something to measure.

## The scenes

1. **Set up.** The instance file is derived from the layout alone and the
   templates are filled in. The administrator provisions twenty-seven
   `bless/` chains: the model, the libraries, the tool, and the stack's
   binaries.
2. **A sanctioned artifact against its own chain.** `attest` is accepted; a
   line is appended to `Regulate.sysml` and it fails with
   `[anchoring] SysModel/Regulate.sysml`; reverted, it is accepted again.
3. **A judgment reads thirteen chains.** `attest judge_ModelWellFormed` runs
   HAMR's type checker and anchors each input to its own `bless/` head:
   `accepted (result clean; anchored; protocol unchecked; stack blessed)`.
   With `--strict` it exits 1: no code-generation run has recorded an
   instance file yet, so its arguments have nothing to be checked against.
4. **A model edit, and code generation that does not wait.** With
   `Regulate.sysml` edited, the judgment fails with exactly
   `[anchoring] SysModel/Regulate.sysml`.
   - *The first promote of a project cannot conform.* Its protocol lists no
     generated file. HAMR runs and exits cleanly; the reference does not
     advance. The instance file is derived again, now from that run's
     reports, and the templates are filled in again.
   - *A failed run.* A syntax error is added for one run: HAMR exits 1 and
     the reference does not advance.
   - *The promote.* The same code generation, recorded in full under one
     signature. The run conforms to the instance file it recorded, and
     `--check` confirms that file is what the run's reports give. The
     reference advances although the model is not blessed:
     `accepted (result clean; not anchored; protocol conforms; stack blessed)`.
   - `in-sync` says what that leaves: 12 of 13 inputs are the blessed ones,
     naming the file.
5. **The administrator blesses afterwards.** One `provision` of the edited
   file. `in-sync` reports 13 of 13 with no second code generation, and the
   well-formedness judgment reads `passed` under `--strict`, with no blessing
   of its own.
6. **Generated code anchored to the promote's reference.** `attest
   judge_GenCodeAnchored --strict` passes. A hand edit of a generated header
   fails with
   `[anchoring] GenCode/rest: … hash drift: types/include/sb_aadl_types.h`;
   restored, it passes.
7. **A judgment about regions.** `GumboVerusConsistent` for the Manage Alarm
   thread reads `Monitor.sysml` and the thread's application file whole, and
   judges only the thread's GUMBO block against the blessed model and its
   marker regions against the promote's copy. It passes strictly. Then:
   - a note is added inside a *neighbour's* contract in the same model file.
     The file as a whole fails its own chain; this judgment still passes;
   - one clause of the thread's *own* contract is weakened: refused with
     `CompContracts/ma: … GUMBO Manage_Alarm_i: assume Figure_A_7 differs`;
   - the model is restored, and a developer adds a line to the application
     file *outside* the markers: passes, since their code is recorded and
     never judged;
   - a line is added *inside* a marker region: refused with
     `RustImpl/ma.woven: … TIME TRIGGERED ENSURES: case REQ_MA_2 differs`.
8. **Audit.** `audit <appraisal>` on three of scene 7's verdicts, reading the
   ledger only. For the one that passed: both copies of each target by
   bundle, slot and digest; the blessing behind each reference, with its
   date, key and note; nine of nine clauses equal on each side; and `the
   reference run of promote/hamr.codegen … read this same region`. For the
   weakened clause and for the hand edit: which clause differs, and with
   `--clause` the clause itself as judged and as referenced.
9. **Conformance, and what the ledger holds.** `conforms <bid>` checks a
   stored run's archived term against its template and the reference run's
   instance file. A protocol directory with one path changed by hand is
   told apart before anything runs: `SysModel/Monitor.sysml: argument
   filepath is not what the instance file gives`. Then what the promote's
   reference rests on, and for the two judgments one line per chain their
   goldens came from: eighteen blessings for `ModelWellFormed`, five of them
   the stack's; four for `GenCodeAnchored`.
10. **Cleanup.** The edit to `Regulate.sysml` is withdrawn from the working
    tree. Code generation leaves about 25 tracked files of the models
    repository rewritten, as a real promote does.

## What the run shows

- **Nothing about the isolette is approved except content.** The
  administrator blesses files and binaries. No protocol, no instance file
  and no code-generation run is blessed by anyone.
- **One judgment reads goldens from many chains**, each named by the kind of
  its target, and the record lists them.
- **A verdict is read apart**: what the tool found (`result`), whether over
  sanctioned bytes (`anchored`), whether the binaries were the blessed ones
  (`stack`), and whether the protocol that ran was the template's instance
  for this project (`protocol`, from the conformance tool). A developer acts
  on the first two; `--strict` demands all four.
- **A code-generation run becomes the reference** when HAMR exits cleanly
  and the run conforms, whether or not its inputs were blessed. Whether they
  were is a comparison made afterwards, so a blessing can follow the run.
- **A judgment can be about a region.** One component's contract is judged
  inside a model file that holds three others, and HAMR's woven code inside
  a file the developer owns. An edit elsewhere in either file changes
  nothing; an edit in the region is refused, naming the clause.
- **Every verdict can be walked back.** From an appraisal, the ledger alone
  gives the bytes that were judged, the bytes they were judged against, who
  blessed those and when, and for a contract whether the code generation
  the verdict relies on translated that same contract.
- **A stale file list is a nonconforming run.** The promote that was filled
  in before the reports existed is recorded and is not the reference.

## What it does not do yet

- **The derive tool runs outside the CVM.** The promote records the
  instance file that is on disk; that it is what the run's reports give is
  checked on the host, by `promote --check`.
- **The alignment judgment's third condition is found, not recorded.**
  `audit` computes whether the promote translated the contract the model now
  blesses. No verdict carries it, so `--strict` does not see it.
- **The verification family.** `VerusVerified` is declared; nothing runs
  Verus here. Tests, scaffolding and C code are listed in the instance file
  and no judgment reads them.
- **Offline judgments.** `in-sync` computes `CodegenInSync` and prints it; it
  is not yet a record in the ledger. `Complete` is declared and not computed.
- **Re-measurement after a command.** The design measures the inputs again
  after the tool has run; these protocols measure them once.
- **Parties.** The administrator and the pipeline are notes on blessings
  signed with the stack's one demo key.
- **`../hamr/workflow.yaml`** is not consulted by any verb.
