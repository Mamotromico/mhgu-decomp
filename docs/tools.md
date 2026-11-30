# Tools

The project's tools, grouped by what they do, and how they connect. This list changes
as tools are added or replaced; keep it current when changing `tools/`.

## Conventions

- Python tools use the standard library only (viking is the exception, as an external
  package).
- Each tool's unit tests live in `tests/<tool directory>/` as plain `unittest` scripts.
  Each runs standalone; `run_tests.py` runs the whole suite.
- Tools write everything derived from the game's executable to the git-ignored
  `baserom/work/`.
- Tools invoke the compiler by the absolute path in `config/toolchain.json`.

## Status

| Status | Meaning |
| --- | --- |
| **Active** | In use. |
| **Planned** | Decided, not yet built. |
| **Under review** | Exists; its role under the current workflow is still being decided. |
| **Retiring** | Removed in the restart (see revamp.md). |

## How they connect

```
game's executable
 ├─► nso_extract.py / refcache.py ─► reference bytes ─┐
 ├─► gotmap.py ─► GOT slots, import → stub map ───────┤
 │                                                    ▼
 │                                   wip/, src/ ─► bytegate.py ─► revalidate.py
 │                                                    ▲
 │                                                    │ extents
 │                                                 ledger ─┬─► validate.py
 │                                                    ▲    └─► gen_compile_db.py
 │                                                    │
 └─► function starts ─┬─► Ghidra (inventory.sh) ─┐    │
                      └──────────────────────────┴─► gen_ledger.py
```

Every tool that reads the ledger does so through `ledgerlib.py`, the single source of
the ledger schema and the shared predicates. `gen_compile_db.py` writes
`compile_commands.json` for clangd and the gate.

## Reference extraction — `tools/nso/`, `tools/ledger/`, `tools/ghidra/`

Getting the original bytes and link metadata out of the game's executable.

| Tool | Purpose | Status |
| --- | --- | --- |
| `nso_extract.py` | Decompresses an NSO's LZ4 sections. Pure Python. | Active |
| `refcache.py` | Cached reference blocks for the gate, extracted directly from the NSO and keyed by its identity. `--check` verifies against the Ghidra dump. | Active |
| `gotmap.py` | Builds the GOT slot → symbol map and the import → PLT stub map from the executable's dynamic metadata. | Active |
| `dump_blocks.sh`, `DumpMemoryBlocks.java` | Dumps the loader-built memory blocks through Ghidra. Fallback for blocks `refcache.py` does not cover. | Active |
| nx2elf (submodule) | Converts the executable to ELF32 for viking and asm-differ. | Planned |
| Function-start collection | Collects function starts from `.ARM.exidx`, `R_ARM_RELATIVE` targets, `bl` targets and tail branches (see [ledger.md](ledger.md#function-boundaries)). | Planned |

## Analysis — `tools/ghidra/`, `tools/nso/`, `.devcontainer/scripts/`

| Tool | Purpose | Status |
| --- | --- | --- |
| `ghidra-headless.sh` | Wrapper around Ghidra's `analyzeHeadless`. | Active |
| `ghidra-gui.sh` | Launches the Ghidra GUI (noVNC or X11). For humans. | Active |
| `inventory.sh`, `InventoryExport.java` | Full auto-analysis, then a deterministic TSV export of functions, data, gaps, externals and blocks. Seeds the ledger. | Active; to be seeded with the collected function starts before analysis |
| `AnnotateFunctions.java` | Machine-readable, annotated disassembly of address ranges. | Under review (model loop) |
| `DisasmFunctions.java` | Plain-text disassembly of a few functions, for reading. | Active |
| `text_align.py` | Aligns two mostly identical binaries shifted by insertions. | Active |
| `compare_sections.py` | Summarises the byte-level difference between two sections. | Active |

## Ledger — `tools/ledger/`

Creating, correcting, checking and reporting the ledger. See [ledger.md](ledger.md).

| Tool | Purpose | Status |
| --- | --- | --- |
| `ledgerlib.py` | Ledger schema, reader and shared predicates. | Active |
| `gen_ledger.py` | Generates the ledger from the collected function starts and the inventory export, and accounts for every `.text` byte. | Active; rewritten in the restart |
| `validate.py` | Checks the ledger's invariants. | Active; `wip/` header checks planned |
| `importstub.py` | Derives import-stub bytes from the GOT map and records the stub rows. | Retiring (stubs are linker output) |
| `report.py` | Exports the ledger as objdiff Report v2 JSON. | Under review (progress reporting) |
| `reconcile.py` | Applies reviewed boundary corrections to the ledger. | Under review (ledger rebuild) |
| `fragments.py` | Advisory lint for entries that look like fragments of a larger function. | Under review (ledger rebuild) |

## Verification — `tools/ledger/`, `tools/build/`

| Tool | Purpose | Status |
| --- | --- | --- |
| `bytegate.py` | Per-function byte gate: compiles one translation unit, resolves relocations, byte-diffs against the reference. The authority for every attempt. | Active |
| `revalidate.py` | Re-gates every decompiled function under a given compiler profile and reports any that stop matching. The gate for a pin change. | Active |
| `linkcheck.py` | Assembles the reconstructed image by byte substitution and compares it to the original. | Under review (viking) |
| viking fork | Post-link, symbol-aware check; progress; diffs through asm-differ. | Planned |
| Rule checker | Hard-rule checks on the LLVM 20 AST tooling. | Planned |

### Viking fork (AArch32)

open-ead/viking (MIT) assumes AArch64. Without a port, `check` cannot decode our
instructions and its ELF module cannot read our relocations. The architecture-specific
code is about 900 lines; the function lists, progress, decomp.me upload and CLI are
architecture-independent.

- **Changes:**
  - `cmd_check/function_checker.rs`: replace the ADRP state machine with an ARM32
    literal-pool and GOT tracker. Pool words are compared as data, never
    disassembled. `b`/`bl` and tail-call handling follow the ARM32 PLT stubs.
  - `cmd_check/capstone_util.rs`: the ARM32 operand model, including shifter operands.
  - `elf/`: ELF32, `R_ARM_*` relocations, a PLT of a 20-byte header plus 12-byte
    stubs, 4-byte GOT entries.
  - `asm_differ/env/diff_settings.py`: the architecture string.
- **Strategy:** first an architecture-abstraction refactor with no behaviour change,
  offered upstream; then the port behind configuration (`arch = "arm32"`), with every
  MHGU-specific value (paths, stub shape, function-list format) in our config.
  Upstream early to follow viking's changes rather than diverge.
- **Verified:** capstone 5.0.x decodes every ARMv8-A FP class (`vsel*`,
  `vmaxnm`/`vminnm`, `vrintm`/`vrinta`, `vcvtp`), NEON (`vmax`/`vmin`/`vld1`) and every
  predicated core form, checked against `arm-none-eabi-objdump` on a 6 MB `.text`
  slice; only undefined and pool-word encodings fail. nx2elf supplies the ELF input.
- **Acceptance:** zero false mismatches on byte-identical pairs, and every synthesized
  corruption caught.

## Build and declarations — `tools/build/`

| Tool | Purpose | Status |
| --- | --- | --- |
| `gen_compile_db.py` | Generates `build/compile_commands.json` from the ledger, for clangd and the gate. | Active |
| `seed_externals.py` | Demangles the ledger's externals into a declaration catalog and header under `include/generated/`. | Under review (declaration strategy) |
| Build-time data extraction | Extracts the constant tables and assets a translation unit needs from the contributor's copy of the game. | Planned |

## Authoring and promotion

| Tool | Purpose | Status |
| --- | --- | --- |
| `wip.py` | Seeds a `wip/` file from the Ghidra draft, re-gates on save with an aligned diff, runs the rule checker, rewrites the header. | Planned |
| Promotion tool | Moves a function from `wip/` into its translation unit in `src/` and strips the header. | Planned |
| `tools/symbols/` | Symbol pipeline: donor parsing, name matching, type emission. See [symbols.md](symbols.md). | Donor parsing, 3DS → MHXX and MHXX → MHGU matching active; type emission planned |
| `SeedFunctionStarts.java` | Seeds function starts from `.ARM.exidx` and `R_ARM_RELATIVE` targets before auto-analysis. | Active (donors); not yet wired into `inventory.sh` |
| `DisableParamId.java` | Headless pre-script: turns off Decompiler Parameter ID for the auto-analysis that follows. | Active (donors) |
| `ExportDtiMap.java` | Exports the DTI class map: name, parent, size, `newInstance`, class vtable and slots. Handles clang (Switch) and armcc (3DS) code. | Active |
| `Setup3dsStatic.java`, `SeedInitArray.java` | Prepare the 3DS static module for analysis: segments, labels, function starts, static initializers. | Active (donors) |
| `join_dti.py` | Pairs two builds' DTI maps by class and vtable slot; carries names and reports function pairs. | Active |
| `ExportCallGraph.java` | Exports each function's ordered calls, function pointers, strings and data references. | Active |
| `cro_link.py`, `LoadCroImage.java`, `BindImportStubs.java` | Link the 3DS static module and its CROs into one program: relocations, imports, import stubs as thunks. | Active (donors) |
| `ctr_extract.py` | Extract a decrypted 3DS cartridge image into `ExeFS/` (decompressed `code.bin`) and `RomFS/`. | Active (donors) |
| `callgraph_match.py` | Matches functions between two builds by call graph from seed pairs (and by link order for builds of one lineage), verifies pairs against their neighbours; scores itself on withheld seeds. | Active |
| `merge_names.py` | Adds a hop's carried names to a symbol table, giving the donor table for the next hop. | Active |
| `class_table.py` | Builds the target's class table (qualified names, parents first) from its DTI map and a named donor's. | Active |
| `ImportSymbols.java` | Imports names, signatures, class namespaces and sized class structures into a Ghidra program. | Active |
| `ExportProperties.java`, `property_fields.py`, `ImportFields.java` | Recover reflected fields from `createProperty()`, check them per class and write them into the class structures. | Active |
| `virtual_names.py`, `ImportVirtualNames.java` | Name virtual functions from the vtable slot they fill, propagated through the class tree, and write the names and signatures into Ghidra. | Active |
| `vtable_names.py` | Names or attributes to a class the virtual functions of all exported vtables (classes without a DTI too), through same-slot method groups and a destructor rule. | Active |
| `ExportVtableSlots.java` | Exports the slots of every exported vtable (`_ZTV`) with the current function names, for `vtable_names.py`. | Active |
| `header_virtuals.py` | Names virtual functions from a library's headers by Itanium vtable order, where slot counts and known names agree (NintendoSDK-NEX). | Active |
| `ExportMethodInputs.java`, `this_static.py` | Decide member or static for class methods the demangler left without `this`, from the registers each reads on entry; members get `this` through `ImportVirtualNames.java`. | Active |

## Model loop — `tools/loop/`, `tools/ledger/`

The model loop's role under the current workflow is an open question; these tools
are kept until it is settled.

| Tool | Purpose | Status |
| --- | --- | --- |
| `run.py` | The driver: select, build context, call the model, write, gate. | Under review |
| `model.py` | OpenAI-compatible chat-completions client. | Under review |
| `bundle.py` | Builds the model's per-function context: annotated disassembly, reference bytes, callees. | Under review |
| `worklist.py` | Selects and orders work from the ledger. | Under review |
| `complexity.py` | Easy-first difficulty ranking of functions. | Under review |
| `shapes.py`, `shape_report.py` | Normalised instruction-shape signatures and a histogram over pending functions. | Under review (templates) |
| `templates.py` | Deterministic source templates for trivial shapes. | Retiring |
| `attempts.py` | Append-only attempt log. | Retiring |
| `nearmiss.py` | Near-miss bank. | Retiring |
| `regate_candidates.py` | Re-gates stored loop candidates. | Retiring |
| `repair.py` | Minimal-edit repair of near misses. | Retiring |
| `benchmark.py`, `experiment.py` | Fixed evaluation sets and per-variant reports. | Retiring |
| `disasm.py` | Decoded instruction pairs for model feedback. | Retiring |

## Tests

| Tool | Purpose | Status |
| --- | --- | --- |
| `run_tests.py` | Runs every `tests/**/test_*.py`. | Active |
