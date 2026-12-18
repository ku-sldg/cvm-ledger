# Replies to Will's review of cvm#13 (bpar)

Branch `feature/bpar-parallel-subprocess`, commit `fc8487d`, pushed. EasyBakeCakeML PR: https://github.com/Durbatuluk1701/EasyBakeCakeML/pull/3 (from the fork ampetz/EasyBakeCakeML; Will's repo refuses direct pushes).

## 0. Review summary (design: passing the CVM its own path; doorman as intermediary)

Replying to the review summary:

> Having to pass the CVM executable in as an argument to itself seems silly and like it almost assuredly cannot be the right design decision. [...] My initial thought jumps to: the AM-doorman could be sort of an "intermediary" that handles the parallelism for free for us, all we have to do is make N calls to it and then await responses?

Agreed the flag was wrong. The CVM now finds its own executable through the OS (`_NSGetExecutablePath` on macOS, `/proc/self/exe` on Linux), so `--cvm_binary` is gone and a bare `cvm` still runs `bpar` with nothing else running, which the test harnesses and the ledger depend on.

https://github.com/ku-sldg/cvm/blob/fc8487d/stubs/FFI/sys_ffi.c#L506-L524

I considered the doorman route: the parent sends the second branch as a request to its own place and the doorman forks. It takes the fork out of the CVM, but `bpar` then needs a doorman up and the place's own address in the session, and the request still has to be split into start and collect to run in parallel. Worth revisiting if the CVM only ever runs behind a doorman.

**Locations and the handle table.** A `bpar` branch is keyed by its `Loc`, the event id of its `cvm_thread_start`, taken from the CVM's monotone event counter, so no two branches started by one process share a key. The spawning side records the child's stdout pipe and pid under that key in a static table in `sys_ffi.c`; collect takes the entry back. The table is per process, so a child CVM, whose counter restarts at zero, keeps its own branches apart from its parent's. The parent never sees the child's numbering: on collect it recomputes `t2`'s events from its own counter, so the trace is numbered as if the branch had run in-process.

## 1. `FrontEnd.v` stdin shim: "Wrong place to solve this. Should be hoisted to EasyBake"

Hoisted. Durbatuluk1701/EasyBakeCakeML#3 adds `TextIO.stdIn` (and `stdOut`, `stdErr`); the shim is gone and the CVM uses `TextIO.stdIn`. CI here needs the 0.6.0 release.

https://github.com/ku-sldg/cvm/blob/fc8487d/theories/FrontEnd.v#L133-L135

## 2. `AM_Handler.v` `build_startup_json`: "We should not define types that are solely JSON resident"

Agreed. `build_startup_json` and `CVM_STARTUP_FILE` were dead and are deleted. The child's stdin bundle is now a record, `CVM_Subprocess_Request` (`AM_Manager_Config` plus `ProtocolRunRequest`), with `Jsonifiable` instances and round-trip proofs in `AM_Manager.v`; the front end decodes it with `from_JSON`.

https://github.com/ku-sldg/cvm/blob/fc8487d/theories/AM_Manager.v#L31-L52
https://github.com/ku-sldg/cvm/blob/fc8487d/theories/FrontEnd.v#L149-L153

## 3. `IO_Axioms.cml`: "should not be hardcoding Jsonifiable typeclass resolution ... hoisted into the Rocq development and a better stub abstraction"

Agreed. `start_par_subprocess` and `collect_par_subprocess` are Rocq definitions now (`IO_Utils.v`) and do the JSON with `to_JSON`/`from_JSON`. The stubs realise two string-level primitives, `spawn_cvm_process : Loc -> string -> Result unit string` and `collect_cvm_process : Loc -> Result string string`, one FFI call each. The `/tmp` handle files are gone too: pipe and pid wait in a per-process table in `sys_ffi.c`, keyed by location.

https://github.com/ku-sldg/cvm/blob/fc8487d/theories/IO_Utils.v#L30-L49
https://github.com/ku-sldg/cvm/blob/fc8487d/theories/IO_Axioms.v#L24-L30
https://github.com/ku-sldg/cvm/blob/fc8487d/stubs/IO_Axioms.cml#L68-L86
https://github.com/ku-sldg/cvm/blob/fc8487d/stubs/FFI/sys_ffi.c#L468-L504

---

## Notes for me (not for posting)

- Axioms: `spawn_cvm_process_axiom` (spawn returns `res tt`), `start_par_subprocess_ret` is now a lemma from it, `parallel_vm_thread_axiom` renamed `collect_par_subprocess_axiom`. Both Rocq definitions are `Global Opaque` after the lemma so the proofs see them as before. All of Verification.v closes; no new `Admitted`.
- Checked: bpar fixture (`bpar_dual_hashfile`) via CLI and via `--stdin` bundle; nested bpar (child spawns a grandchild, 3 concurrent cvm processes observed, 3 digests); a term with no bpar; malformed bundle rejected with a clear error; no files left in /tmp.
- Built against spec/manifest-tools v0.6.0 installed in `~/Claude_workspace/.rocq-main-prefix` (ROCQPATH), since the opam switch holds the prov branches.
- Posted 2026-12-18 (summary comment + three thread replies). `PR_DESCRIPTION.md` removed in `0fd32f9`; PR 13 description and title rewritten.
