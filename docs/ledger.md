# Ledger

The ledger is the committed record of every symbol in the game's executable. It is
the progress denominator and the universe every other tool draws from: the work
queue, the gate's extents, the build inputs and the published progress.

Binary facts referred to here (blocks, `.ARM.exidx`, PLT and GOT) are in
[binary.md](binary.md). How code moves from `wip/` to `src/` is in
[workflow.md](workflow.md).

## Properties

- **Committed.** The ledger lives in git as a stable denominator. A linker map, a
  disassembler dump or a directory scan would change with tooling; the ledger changes
  only through reviewed edits.
- **Typed.** Each entry carries a kind and the attributes needed to describe it, so
  one file describes the symbols and drives the tools.
- **Keyed by address.** Externals, which have no address, are keyed by name.
- **Partitioned.** Within each content block, entries tile the block exactly: no
  overlaps and no holes. In `.text` the partition ends where the PLT begins; the PLT
  is linker output (see [binary.md](binary.md#import-stubs)).
- **Single schema owner.** `ledgerlib.py` defines the schema and the shared
  predicates. Every tool that reads the ledger imports them, so no two tools can
  disagree about what an entry means or what counts as decompiled.

## Schema

| Column | Values | Meaning |
| --- | --- | --- |
| `addr` | 8-digit lowercase hex | Start address; empty for externals |
| `kind` | see [Kinds](#kinds) | Who produces the entry's bytes |
| `name` | symbol name | The exact linked name (mangled for C++), or a placeholder (see [Naming](#naming)) |
| `name_src` | `binary`, `donor`, `guess`, `generated` | Where the name came from (see [Name sources](#name-sources)) |
| `bind` | `GLOBAL`, `WEAK`, `LOCAL`, empty | Linkage once known; empty means unknown |
| `size` | bytes | Partition size (see [Size and extent](#size-and-extent)); empty for externals |
| `origin` | `game`, `mt`, a library id, `unknown` | Whose code it is (see [architecture.md](architecture.md#origin)) |
| `unit` | empty, `<module>/`, `<module>/<file>` | Where the entry belongs in `src/` (see [Units](#units)) |
| `decompiled` | `true`, `false` | Whether the entry is in `src/` |

```text
addr      kind      name           name_src   bind    size  origin  unit           decompiled
60501848  function  func_60501848  generated          92    game    nEnemy/cEm001  false
6172f120  data      D_6172f120     generated          48    mt                     false
          external  _ZN2nn2os…     binary     GLOBAL        nnsdk                  false
```

A library id is a short lowercase name (`nnsdk`, `nex`, `pia`, `curl`); an external's
origin is the library that provides it.

An entry's block follows from its address and the block table (the inventory's
`inventory.blocks.tsv`, see [binary.md](binary.md#memory-map)); it is not stored.

### Kinds

Kinds separate entries by who produces their bytes, which decides what enters the work
queue.

| Kind | Produced by | In the queue |
| --- | --- | --- |
| `function` | Code a contributor writes | Yes |
| `data` | A definition a contributor writes: globals, tables, strings | Yes |
| `vtable` | The compiler, from the class declaration and the unit that emits it | No |
| `typeinfo` | The compiler: RTTI objects and their name strings | No |
| `external` | A separate SDK binary, resolved at load time | No; no address |

- `vtable` and `typeinfo` entries count in the denominator and become decompiled when
  their unit emits them. Only SDK code carries RTTI; game code has none, matching the
  pin's `-fno-rtti`.
- Thunks and static initializers are `function` entries.
- The PLT stubs are not entries. They are linker output: the import → stub map the
  gate needs comes from `gotmap.py`, and the linked build regenerates the PLT.

### Name sources

| Value | Source |
| --- | --- |
| `binary` | The executable itself: `.dynsym` names of externals and exports, RTTI class names |
| `donor` | Carried from the donor builds through function matching (see [symbols.md](symbols.md)) |
| `guess` | Reconstructed without evidence |
| `generated` | A placeholder |

A `binary` name of an external or exported symbol is the name the loader resolves and
is never replaced. Elsewhere, a donor name takes priority.

### Units

`unit` records where an entry belongs in `src/`. A module is the directory part.

| Value | Meaning |
| --- | --- |
| empty | Unassigned |
| `nEnemy/` | Module known, translation unit not yet chosen |
| `nEnemy/cEm001` | Translation unit `src/nEnemy/cEm001.cpp` |

- Units are assigned from evidence (recovered names, donor modules), and can be set
  before any code is written.
- The `wip/` path uses the module: `wip/nEnemy/func_<addr>.cpp`, or
  `wip/unassigned/` when `unit` is empty.
- An entry with `decompiled` `true` has a full translation-unit path.
- Library entries use the library's own build tree, as Odyssey's file list does
  (`nex/Externals/curl/lib/url`).

### State

`decompiled` is binary: an entry is decompiled when it is in `src/`. There is no stored
intermediate tier. Gate verdicts are never stored in the ledger; they are recomputed by
re-gating.

## Size and extent

An entry has two lengths, and tools use each for a different purpose.

- **Partition size** is the distance from the entry to the next entry in its block;
  the last entry in a block ends at the block end. Partition sizes sum exactly to the
  block, which makes the denominator stable and complete.
- **Verified extent** is the function's instructions plus the literal-pool words they
  reference, including alignment bytes between them. The gate compares exactly this
  extent; the partition is only an upper bound.

Ghidra reports a function's length as the span from its first to its last
instruction. For non-contiguous functions that span overlaps the function in its hole
and leaves interior pools and jump tables unclaimed, so the ledger never uses it as a
boundary.

Byte accounting follows the same split: totals use partition sizes, decompiled bytes
use verified extents. A decompiled entry without a consistent extent is an error,
never a silent fallback to its partition.

## Seeding

The ledger is built from the executable and a Ghidra inventory, then owned by hand.

| Source | Provides |
| --- | --- |
| The executable's function-start evidence | Function boundaries in `.text` (below) |
| `.dynsym` / `.dynstr` | Externals: exact mangled names and bindings |
| Ghidra inventory | Function bodies, data cut points in `.rodata` and `.data`, gaps, and block extents |

### Data granularity

Data is split at object boundaries, not at every word Ghidra defines: vtables, RTTI
objects, objects with recovered names, and tables that code references. The bytes
between them stay in larger `D_<addr>` entries until evidence splits them, through the
[symbol identity](#symbol-identity) rules.

### Function boundaries

No single source lists every function (see
[binary.md](binary.md#function-boundaries)). Boundaries are built in four steps:

1. **Collect starts from the binary** (`tools/nso/function_starts.py`): the evidence
   in [binary.md](binary.md#function-boundaries), written to
   `baserom/work/starts/starts.tsv`, one row per start with its evidence.
2. **Seed Ghidra with the starts** (`inventory.py seed`), so it creates a function at
   each one and follows the code from there to find bodies and ends.
3. **Account for every byte.** Between one start and the next, every byte is an
   instruction reached from that start, a literal-pool word it references, or
   alignment padding. Leftover bytes that disassemble as code are unreferenced
   functions; they are reviewed and added as starts.
4. **The gate confirms.** A function that byte-matches proves its own boundaries; a
   boundary error shows up as a function that cannot match.

A function start that Ghidra's own analysis reports but no binary evidence supports is
reviewed, not added automatically.

This follows the approach FETCH published for x86 (exception-handling data plus
function pointers, calls and tail calls), adapted to ARM: `.ARM.exidx` gives starts
without lengths, literal pools sit between functions, and returns and tail calls can
be conditional.

### Symbol identity

The ledger owns segment boundaries. Every entry is a cut point, so recording a new
address is a split.

- **Renaming is conservative.** Discovering a name renames an existing entry; it never
  introduces a boundary.
- **Nested symbols are reference material.** Struct members, vtables, RTTI, jump
  tables and literal pools are real facts, but they live in a separate review table,
  never in the ledger. Adding one as an entry would re-split a segment, change the
  denominator and orphan decompiled work.

### Ghidra inventory

`inventory.py` drives the project's annotated program, `mhgu-decomp:/main.nso` (see
[symbols.md](symbols.md)). It never imports or re-analyses it.

```sh
python3 tools/ghidra/inventory.py         # export, read-only
python3 tools/ghidra/inventory.py seed    # back up the project, then apply starts.tsv
```

- `export` runs `InventoryExport.java` and writes deterministic TSVs to
  `baserom/work/inventory/`. It fails when the export holds no function.
- `seed` copies the project to `baserom/ghidra/backups/<project>-<time>/`, then runs
  `SeedFunctionStarts.java` with `starts.tsv`: a start inside an existing function
  splits it, and the split function's body is re-flowed. Names and types are kept.
  Starts it cannot apply, and functions with no start in the file, are listed in
  `baserom/work/starts/seed.log` for review; none is removed.
- Ghidra must not have the project open. `GHIDRA_HOME` and `GHIDRA_HEADLESS_MAXMEM`
  (default `8G`) are read from the environment; `--project-dir`, `--project`,
  `--program`, `--out` and `--starts` override the defaults.

| `inventory.tsv` | Cut-point candidates | `addr kind size name block block_class thunk entry exported noncontig` |
| `inventory.nested.tsv` | Reference-only symbols | `addr kind name block parent` |
| `inventory.gaps.tsv` | Initialized bytes claimed by no function or data | `block block_class addr size` |
| `inventory.externals.tsv` | Imports, parsed from `.dynsym` | `name bind` |
| `inventory.blocks.tsv` | Memory-block extents | `block block_class addr size` |

Export rules:

- **Block class** (`block_class`). `content` blocks are the game image (`.text`, `.rodata`,
  `.rodata.1`, `.data`, `.data.1`, `.bss`) and are the only ones that feed the
  denominator. `metadata` blocks are the dynamic-linking structures the loader builds
  (`.dynstr`, `.dynsym`, `.rel.dyn`, `.rel.plt`, `.hash`, `.gnu.hash`, `.dynamic`,
  `.got`, `.got.plt`, `.init_array`); they are emitted, tagged, for completeness. The
  loader's synthetic `EXTERNAL` block is skipped.
- **Function discovery.** Unseeded, Ghidra finds functions by following calls from
  code it already knows, so a function reached only through a pointer stays in a
  gap. It can also fold a tail-called function into its caller's body. The function
  starts from [Function boundaries](#function-boundaries) seed it.
- **Function size** is the contiguous range of the body that holds the entry point.
  Ghidra's first-to-last-instruction span is not exported: for a non-contiguous body
  it overlaps other code. `noncontig` flags those bodies.
- **Cut points.** Functions in executable blocks, and top-level data in non-executable
  blocks. Data inside `.text` (literal pools, jump tables) goes to the nested file.
- **Gaps** cover initialized blocks only. The ledger fills `content` gaps outside
  `.text` with `D_<addr>` entries so the denominator is complete; a gap in `.text` is
  resolved by the byte accounting in [Function boundaries](#function-boundaries).
- **Externals** come from `.dynsym` directly. Ghidra demangles external symbols during
  analysis, and only the dynamic string table keeps the exact mangled name, which also
  pins the signature.
- **Names** are Ghidra's, namespace-qualified, for reference only. The ledger takes
  names and their `name_src` from the symbol pipeline and the binary.
- **One row per symbol.** Aliases are resolved when the ledger is built, not in the
  export.
- **Determinism.** Output depends only on Ghidra 12.1.2 and the state of the
  program. Two runs over the same program are byte-identical.

Known gaps in the export: data is found only where something references it, so
computed-offset tables can be missed; struct and array components are not
enumerated; the nested `kind` column is not yet discriminating; and `exported` is true
for nearly every symbol in a stripped image (`entry` is the meaningful flag).

## Naming

Names are **discovered, not invented**. An unknown symbol keeps an address-based
placeholder until its real name is known. Renaming edits the existing entry; it never
adds a second symbol.

| Form | Meaning | Example |
| --- | --- | --- |
| `func_<8hex>` | Unknown function | `func_60001234` |
| `D_<8hex>` | Unknown data | `D_6172f000` |
| `g_<name>` | Data with external linkage | `g_Name` |
| `s_<name>` | Data with internal linkage | `s_Name` |

- Placeholders keep the full address including the `0x60000000` base.
- **Scope prefixes** apply once linkage is known, independently of whether the name
  is: `D_<addr>` (nothing known), `s_<addr>` (internal, name unknown), `g_Name`
  (external, named).
- These conventions cover symbols with no recovered original name. Recovered Capcom
  names are used as they are.
- **Internal symbols** live in a namespace per module. Internal names do not affect
  the bytes (no mangling into the executable, no dynamic relocation), so the
  namespace costs nothing at the match.
- **Externals and class members** are reproduced exactly from the executable
  (`.dynsym`, RTTI). Their mangling encodes parameter types and `const`, so a correct
  name also checks the signature.
- **Guessed names** carry `name_src` `guess`, so a name reconstructed without evidence
  is never mistaken for one with evidence.
- **Ghidra's auto-names** (`FUN_`, `DAT_`, …) are kept in the inventory as provenance,
  never used as ledger names.

## File format

The ledger and the inventory share one format: **TSV with a mandatory header row, one
record per line.**

- Three readers use the same rows: Ghidra scripts produce them, Python tools consume
  them, and humans review them in `git diff`. Line-oriented TSV serves all three:
  `sort`, `awk`, `join` and `diff` work, review stays per record, and parsing needs no
  dependency.
- The one invariant is that no field contains a tab or newline. Producers assert it.
  Itanium-mangled names never contain either.
- The header row makes the schema self-describing, so columns can be added without
  position drift.
- Because the ledger builder is close to an identity mapping of the inventory, a diff
  between the two shows exactly where a human overrode the draft.
- A git-ignored SQLite database is fine as a local analysis aid. Committed data stays
  TSV.

## Invariants

`validate.py` checks the ledger on every change:

- the header matches the schema and every row has the same field count
- every field is within its declared domain; addresses are 8-digit lowercase hex
- `addr` is unique for addressed entries, `name` for externals
- entries are ordered by `addr`, externals last
- `decompiled` agrees with `src/`: every `true` entry is defined in its unit's file,
  and every symbol defined in `src/` is `true`
- `unit` is empty, a module ending in `/`, or a translation-unit path; a decompiled
  entry has a translation-unit path
- within each block, consecutive entries are adjacent: no overlaps, no holes
- with `--blocks`, each block's first and last entries meet the block bounds; in
  `.text` the last entry ends at the PLT
- generated names match their kind (`func_`/`D_` plus the address);
  other names are kept verbatim

## Progress

Progress is reported over Capcom's code. The denominator is every `game` and `mt`
entry with bytes, of any kind except `external`, reported together and per origin;
library and `unknown` entries stay out. An alias or zero-size entry counts in neither the
numerator nor the denominator. Functions are the headline; all counted kinds are
reported alongside.

- **decompiled:** entries in `src/`, which passed the gate, the rule checker and
  human review: the ledger's `decompiled` column, which `validate.py` checks against
  `src/`.
- **linked:** decompiled functions that viking `check` verifies in the linked build.
  Every linked function is also decompiled. Not stored; recomputed by the check.

Both are reported as counts and as bytes (verified extents; partition sizes until the
extents are computed). `ledgerlib.py` holds the predicates (`counted`, `decompiled`,
`progress`).
