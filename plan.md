# Plan

Pending work and open questions. Facts live in [`docs/`](docs/); this file holds
only what is not done or not decided yet.

## Restart

- [ ] Clear and rebuild the ledger (`config/main/ledger.tsv` and generated state).
- [ ] Delete all current `src/**/*.cpp` and the old attempt backlog.
- [ ] Revise `tools/`: keep the survivors, remove the retired subsystems, and add the
      new tooling (see [docs/tools.md](docs/tools.md)).
- [ ] Update the devcontainer: LLVM 20, the `clang-4` symlinks, the `PATH` change, the
      added pins and the submodules.
- [ ] Symbol and data-model groundwork, in parallel with the viking fork.
- [ ] Redo the decompilation from scratch under the new rules.

## Symbol pipeline (`tools/symbols/`)

- [x] Identify and acquire donors
- [ ] Parse the 3DS CRS/CRO symbol tables into a semantic name database (class →
      methods, signatures, fields, enums, hierarchy)
- [ ] Ghidra headless on MHXX 1.0: name string → DTI struct → vtable/methods →
      `name → address` map
- [ ] Join the 3DS database with the MHXX 1.0 map on class and signature
- [ ] Normalized byte-signature matcher (masking immediates and pool words) for the
      hops to MHGU, reporting per-hop function match rates
- [ ] Import matched names and class structure into the MHGU Ghidra project
- [ ] Emit the first type headers (`include/`) from the DTI class map
- [ ] Classify the ledger (game / sdk / oss / unknown)
- [ ] Later, if obtainable: MHXX 3DS, for expansion-monster symbols

## Open questions

1. **Model loop.** What `run.py` becomes: its queue order, prompts, and use of the
   rule checker.
2. **Rule set.** Which of lemiur's `[match]` rules apply to clang 4.0.1 and C++17,
   with one matcher per rule.
3. **Stale-draft window.** How long before an inactive draft PR is closed.
4. **Templates.** Whether any template mechanism is worth rebuilding under the new
   rules.
