# Plan

Pending work and open questions. Facts live in [`docs/`](docs/); this file holds
only what is not done or not decided yet.

## Restart

- [ ] Clear and rebuild the ledger (`config/main/ledger.tsv` and generated state), with
      the names and class attribution from the symbol pipeline: game / MT Framework /
      sdk / oss / unknown, source files grouped by static initializer (one per file;
      the game has no Capcom source paths in its strings).
      > **Decided (2026-12-03):** `class` is replaced by `origin`: `game`, `mt`, a
      > library id (`nex`, `pia`, `curl`, …) or `unknown`, following BotW and Odyssey;
      > no separate sdk/oss split. Virtual-slot names stay `func_` placeholders until
      > they can be mangled exactly. The classifier comes before the rebuild.
- [x] Delete all current `src/**/*.cpp` and the old attempt backlog (`baserom/work/attempts/`, `baserom/work/nearmiss/`).
- [ ] Revise `tools/`: keep the survivors, remove the retired subsystems, and add the
      new tooling (see [Tools revision](#tools-revision) and [docs/tools.md](docs/tools.md)).
- [ ] Update the devcontainer: LLVM 20, the `clang-4` symlinks, the `PATH` change, the
      added pins and the submodules.
- [ ] Symbol and data-model groundwork, in parallel with the viking fork.
- [ ] Redo the decompilation from scratch under the new rules.
- [ ] Write `CONTRIBUTING.md` (PR flow, claims, review, licensing): `AGENTS.md` and
      `docs/workflow.md` link to it, and it does not exist.
- [ ] README.md (human-written) is stale: it links the deleted
      `docs/compiler-identification.md` (now `docs/compiler.md`) and still describes the
      near-miss bank and templates.

## Tools revision

One at a time, before the ledger rebuild: read the tool, decide keep, rewrite or delete with a reason and report back to the user. After user confirmation on the course of action, fix what depends on it, update its tests and [docs/tools.md](docs/tools.md).

1. [x] Remove the model loop (`tools/loop/`, `tests/loop/`, `config/model.json`) and the
       empty `tools/forge/`. It comes back as a new tool, ideally visual, for both
       model runs and manual decompiling. `docs/llm-harness-design.md` removed;
       its surviving decisions are in `docs/workflow.md`.
2. [x] `regate_candidates.py`: deleted; it re-gated the old attempt log's candidates.
3. [x] `templates.py`, `shapes.py`, `shape_report.py`: deleted. The templates emitted
       fixed-offset accessors on untyped pointers, which the new rules forbid, and a
       template cannot know the class type the source must use. The shape decoder and
       report existed only to choose templates.
4. [x] `complexity.py`: deleted. Its easy-first ranking served only the old loop; the
       decompiling tool picks its own queue order. The image helpers its users needed
       (`load_text`, `body_of`, `function_extent`) moved to `refimage.py`.
5. [x] `AnnotateFunctions.java`, `DisasmFunctions.java`: deleted. The first fed the old
       loop's context bundles; the second read idioms before the project was analysed.
       The decompiling tool can disassemble with capstone from `refimage.py` bytes and
       ledger names, without starting Ghidra for each function.
6. [x] The gate. Kept: `bytegate.py`, `gotmap.py`, `refcache.py` (the one source of the
       reference `.text`; `refimage.load_text` reads through it) and `disasm.py` (the
       decoded diff in mismatch reports). Deleted: `dump_blocks.sh` and
       `DumpMemoryBlocks.java`, the Ghidra fallback and `refcache --check`: the gate only
       reads `.text`, which equals the NSO slice. `bytegate.py SOURCE [ADDR]` now takes
       any source file (the address comes from a `func_<addr>.cpp` name), reads only
       `addr kind name size` from the ledger (so it works on both schemas), derives the
       extent from the inventory span through `refimage.function_extent` (`--body`
       overrides), and no longer writes the ledger (`--update` and the `gate` provenance
       removed). `linkcheck.py` still uses its ELF and relocation helpers unchanged.
7. [x] `revalidate.py`: rewritten. It walks `src/` (or given paths), compiles each file
       once and gates every function the object defines against the ledger entry of the
       same name, in-process through the gate's `compile_source` / `gate_function` /
       `GateContext`. A function missing from the ledger or a compile error fails.
       `config/main/revalidate-known-residuals.tsv` deleted: `src/` holds only matching
       code, so there is no residual to accept. Interim: it overlaps `linkcheck.py`
       (same compile and relocation resolution) and merges into it at item 14.
8. [x] `importstub.py`: deleted. Import stubs are linker output and not ledger entries
       in the new schema; `gotmap.py` gives the import → stub map. `gen_ledger.py` and
       `ledgerlib.py` still mention the `import-stub` kind until their rewrite.
9. [x] Function-start collection (planned): `.ARM.exidx`, relocations, branch
       targets; `SeedFunctionStarts.java` wired into `inventory.sh`; review
       `InventoryExport.java`.
       > **Done (2026-12-03):** `tools/nso/function_starts.py` (no Ghidra) writes
       > `starts/starts.tsv` with each start's evidence; 72,005 starts, a superset of
       > the seeded donor analysis. `SeedFunctionStarts.java` now reads that file and
       > can split an analysed program's functions. `inventory.sh` replaced by
       > `inventory.py` (`export` read-only, `seed` with a project backup), both on the
       > annotated `mhgu-decomp:/main.nso`, never re-analysing it.
       > `InventoryExport.java`: `source`/`name_class` dropped, `class` renamed
       > `block_class`, function `size` is the contiguous range holding the entry.
       > `inventory.py seed` (1,381 created, 868 split, none failed), then `export`:
       > the 72,005 functions below the PLT equal `starts.tsv`; 5,211 non-contiguous
       > bodies; 198 `.text` gaps (27,893 bytes) left for the byte accounting in
       > `gen_ledger.py` (item 11).
       - [x] Follow-up: tail branches inside the caller's range need the
             stack-pointer check.
             > **Done (2026-12-03):** a `b` right after an `lr`-restoring epilogue
             > with the same condition, whose target cannot be fallen into, is a tail
             > call: 44 more starts (72,049), all `push` prologues; the 2 shared
             > endings and an early-dropped frame (`pop` then `bne`) are rejected and
             > tested. Re-seeded (44 created, 34 split) and re-exported: functions
             > below the PLT equal `starts.tsv`. Leaf tail calls (no saved `lr`) stay
             > undetectable; sampled candidates were all internal.
       - [x] Follow-up: the module header at `0x60000000` was taken as a start
             (the boundary review under item 11 found it).
             > **Done (2026-12-03):** no start before the end of the `MOD0` block;
             > `entry` is now the target of a branch in the first word (none here).
             > 72,048 starts. Ghidra still has `FUN_60000000`, so the inventory holds
             > one function more than `starts.tsv` until it is removed by hand.
10. [x] `ledgerlib.py`: the schema in [docs/ledger.md](docs/ledger.md).
        > **Done (2026-12-03):** rewritten on the 9-column schema (`addr kind name
        > name_src bind size class unit decompiled`; kinds `function data vtable
        > typeinfo external`). Reader checks the header (all columns, or the ones a
        > caller names); canonical writer; single-line editor keyed by `addr` or an
        > external's name; placeholder names; units; block table read from
        > `inventory.blocks.tsv`; progress counts `game` entries of any kind but
        > `external`, `unknown` excluded. Reviewed users updated: `bytegate.py` and
        > `revalidate.py` read only `addr kind name size` (so they read both ledgers),
        > and GOT-slot naming takes `vtable`/`typeinfo` entries as objects. Not yet
        > reviewed, left alone and now failing to import: `validate.py`,
        > `reconcile.py`, `gen_ledger.py`, `report.py` (and their tests).
11. [ ] `gen_ledger.py`: rewrite on the collected starts, the inventory and the symbol
        pipeline's names and classes.
    - [x] The origin classifier comes first (`classify.py`; see the symbol pipeline's
          "Classify the ledger" item).
    - [ ] After the rebuild, run the ledger's readers against the new real ledger
          (`bytegate.py`, `revalidate.py`, then each tool as its item lands) to confirm
          they work; until then they are tested against fixtures only.
12. [ ] `validate.py`: the documented invariants; `wip/` header checks later.
13. [ ] `reconcile.py`, `config/main/ledger.overrides.tsv`. `fragments.py` deleted:
        function-start collection (item 9) should get the starts right at the source.
14. [ ] Progress: `report.py` (kept: the objdiff report format outlives decomp.dev; moves
        to the new schema's `decompiled` column), `linkcheck.py`. Merge `revalidate.py`
        into `linkcheck.py`: one tool that compiles `src/` once per file through the
        gate's `compile_source` / `gate_function` / `GateContext`, reports per-function
        failures (mismatch, compile error, not in the ledger) and the whole-image result,
        and keeps `--toolchain` / `--clang` for pin changes. Then delete `revalidate.py`
        and its tests, and update `docs/compiler.md` (Changing the pin) and
        [docs/tools.md](docs/tools.md). Both are stopgaps until the viking `check`.
15. [ ] Build inputs: `gen_compile_db.py`, `seed_externals.py`.
16. [ ] `run_tests.py` and a last pass over [docs/tools.md](docs/tools.md).

## Symbol pipeline (`tools/symbols/`)

- [x] Identify and acquire donors
- [x] Parse the 3DS CRS/CRO symbol tables (`cro_symbols.py`; names and signatures
      only, the 3DS carries no fields or enums)
- [x] Dump the MHXX 1.0 dynamic symbols (`nso_dynsym.py`)
- [x] Ghidra on MHXX 1.0: name string → DTI struct → vtable/methods →
      `name → address` map (`ExportDtiMap.java`)
- [x] 3DS static module in Ghidra and its DTI map (`dti_3ds/`); vtable-slot join
      with MHXX 1.0 (`join_dti.py`): 47 new names, 11,544 consistent function pairs
- [x] Call-graph matching 3DS → MHXX 1.0 (`callgraph_match.py`), on the static module
      linked with its CROs (`cro_link.py`): 25,365 function pairs, 1,336 new names,
      ~98 % precision on withheld seeds
- [x] Vtables of abstract classes from symbols and derived constructors
      (`ExportDtiMap.java`): 3DS 2,619 / 2,764 classes, MHXX 1.0 3,193 / 3,205;
      vtables segmented by inheritance for alignment
- [ ] The remaining unmatched named 3DS functions (1,470 static, 648 CRO exports):
      mostly ambiguous rather than missing
- [x] MHXX 1.0 → MHGU (`callgraph_match.py --address-order`, link order preserved):
      68,905 function pairs (96.4 % of MHXX), 4,721 of 4,842 names carried, 99.9 %
      precision on withheld seeds; merged table `symbols/mhgu_merged.tsv`
- [ ] Normalized byte-signature matcher (masking immediates and pool words): likely
      unnecessary now; revisit only for the 3,027 unpaired MHGU functions
- [x] Import matched names and class structure into the MHGU Ghidra project
      (`baserom/ghidra/mhgu-decomp`, `ImportSymbols.java`): 3,205 class structures,
      13,476 demangled names, 11,354 DTI labels
- [x] Reflected fields from `createProperty()` (`ExportProperties.java`,
      `property_fields.py`, `ImportFields.java`): 6,921 fields in 1,006 classes,
      MT value types defined
- [x] Re-check the MHXX 1.0 → MHGU names: neighbour verification in
      `callgraph_match.py` dropped 126 pairs (16 named, mostly NEX/Pia job steps;
      no correct withheld pair lost, wrong 3 → 1); project replayed from the
      pre-import backup (`LocalDecideNextHost` is now `PacketOut::~PacketOut`).
      3DS → MHXX rerun with `--verify neighbours --min-agreement 0.2` (13 names
      dropped, no correct withheld pair lost, wrong 11 → 9), then both later steps
      rerun
- [x] Virtual functions named from their slot (`virtual_names.py`; 14,406) and from
      all exported vtables (`vtable_names.py`; 2,957 named, 2,793 attributed to a
      class)
- [x] forge and MHGURecomp checked (`baserom/work/ext/`): forge's MT headers named
      the `cResource` and `MtStream` slots and the property type codes
- [x] NEX and Pia from outside sources: NintendoSDK-NEX headers (`header_virtuals.py`;
      50 functions in 28 vtables); SwSh corroborates only. Optional lead if a donor
      turns up: a build with full symbols (Splatoon 2 ≤3.1.0: NEX 4.3.3, Pia 5.9.1)
- [x] Member or static for methods without `this` (`this_static.py`): 3,648 given
      `this`, 447 left with a reason
- [ ] Name functions from strings that name them. Pia registers each job step as a
      function pointer with its name string (`Job::Step`). A first pass that pairs
      them by reference order agrees with the existing name 211 times and differs 11
      times, and leaves 100 functions with several candidate strings: the pairing
      must come from the call's own arguments, through the decompiler. NEX protocol clients print traces with the
      full signature (`AccountManagementClient::FindByNameRegex(ProtocolCallContext*,…)`).
      764 such strings, 390 naming no function yet, many of them NEX result-code
      names rather than functions: perhaps 100–150 new names
- [ ] Name the largest unnamed introduced vtable slots by hand (`cUIObject` 10,
      17–19; `cRemoteProcedure` 9): about 1,300 functions
- [ ] Type the remaining demangler placeholders (`/Demangler`, about 670 non-DTI
      types; the MT value types are done)
- [ ] Size embedded-class properties (type 1, 178 fields) from the embedded class's
      DTI, and the rarer geometry type codes
- [ ] Emit the first type headers (`include/`) from the DTI class map
- [x] Classify the ledger (game / sdk / oss / unknown). 40,101 of 63,370 functions
      (15.3 MB) still have Ghidra's default name and 2,597 a `func_<addr>`
      placeholder: the classification shows how much of that is game code with no
      donor
      > **Decided (2026-12-03):** this sets the ledger's `origin` (see the Restart
      > note). Library units come from Odyssey's file list by name (`lib_units.py`),
      > spread by link order.

      > **Done (2026-12-03):** `classify.py` and `lib_units.py`, see
      > [docs/symbols.md](docs/symbols.md#origin). Of 72,048 starts: game 46,772, mt
      > 17,320, pia 3,860, nex 3,681, curl 363, zlib 29, nnsdk 7, rt 2, unknown 14.
      > 12 origin changes are listed for review.
    - [x] Review `origin_mhgu.boundaries.tsv` by hand.
          > **Done (2026-12-03):** all 12 changes checked (code, strings, calls,
          > Odyssey's object order). It led to three classifier fixes (engine seeds
          > `nLayout`, `rDLCPackage`, `cStateMachineBase`; zlib's error table as
          > markers; a calls step that sweeps in from each side, callers before
          > callees) and the item 9 header fix. Every classified function agrees
          > with the review; 14 stay `unknown`.
    - [ ] Review the seed lists (`MT_SEEDS`, `GAME_SEEDS`) root by root.
    - [ ] Optional lead: dump a second MT Framework Switch game (Mega Man 11, Dragon's
          Dogma: Dark Arisen; check it's 32-bit) and match its code to confirm what
          is `mt`.
- [x] MHXX 3DS cartridge extracted (`ctr_extract.py`): retail modules import
      anonymously, so it has no game names. Kept only as a possible armcc bridge

## Open questions

1. **Decompiling tool.** The replacement for the removed loop: one tool, ideally
   visual, for model runs and manual decompiling; its queue order, prompts and use
   of the rule checker.
2. **Rule set.** Which of lemiur's `[match]` rules apply to clang 4.0.1 and C++17,
   with one matcher per rule.
3. **Stale-draft window.** How long before an inactive draft PR is closed.
