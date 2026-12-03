# Architecture

An overview of the project: what is decompiled, how the pieces fit together, where
things live, and which tools and external projects it is built on. Each section links
to the document that covers its topic in depth.

## Scope

The project decompiles and byte-matches **Capcom's code**: MHGU game logic and
Capcom's MT Framework. This is the code MHGU shares with MHXX, the 3DS games and other
Capcom titles.

The game's executable also contains statically linked library code: NintendoSDK-NEX,
pia, Nintendo's libcurl port, and libc/libc++ support code. The `nn::` service APIs
are imported from separate modules and are not part of the executable. See
[binary.md](binary.md) for the inventory.

Library code is attributed to its library and excluded from the progress denominator. It is filled
in from outside sources, in this order:

1. **Open components** (curl, libc++): the upstream source at the identified version,
   compiled with the pin and byte-verified.
2. **Nintendo code** (NEX, `nn::`): community matching decompilations.
3. **Anything left**, once a full-binary link becomes a goal: decompiled here, or
   linked from objects extracted at build time from the contributor's own copy of the
   game. Extracted objects are never committed.

The current definition of done is a per-function byte match on game code. A
full-binary link is a later goal.

### Origin

Every ledger entry records whose code it is: **`game`** (MHGU's own code), **`mt`** (MT
Framework, Capcom's engine), the id of the library it comes from (`nex`, `pia`,
`curl`, …), or **`unknown`**. `game` and `mt` are Capcom's code and count toward
progress; keeping them apart gives per-layer progress and lets other MT Framework
projects reuse the `mt` attribution. Library code follows the community convention
(BotW, Odyssey): it is attributed to the library that ships it, and its `unit`
mirrors that library's build tree, whatever its licence. Origin is derived from
recovered names, link order, build-path strings and version tags, assert paths and
calls (see [binary.md](binary.md#origin-signals)).

## How it fits together

```
donor builds ──► symbol pipeline ──► include/ (types)
                        │
game's executable ──► ledger ──► wip/<module>/func_<addr>.cpp
                                      │  bytegate + rule checker + human sign-off
                                      ▼
                                 src/ (translation units) ──► linked build ──► viking check
```

- **Symbol pipeline.** Names, signatures and class structure are recovered from donor
  builds (MHXX 1.0 reflection strings, MHX 3DS CRO symbol tables) and carried to MHGU
  through byte-level function matching. Types are emitted into `include/`. See
  [symbols.md](symbols.md).
- **Ledger.** The committed record of every symbol in the executable: identity, kind,
  classification and state. Function boundaries come from evidence in the executable
  itself. It is the progress denominator and the work queue. See
  [ledger.md](ledger.md).
- **`wip/`.** One function per file, with a hash-bound provenance header. Anyone can
  pick up any file. See [workflow.md](workflow.md).
- **`src/`.** Reconstructed translation units, holding matched code only. A function
  is done when it is in `src/`.
- **Gates.** bytegate verifies one function before linking; viking `check` verifies
  the linked build. See [Gates and diffs](#gates-and-diffs).
- **Progress.** Two figures over game code: **decompiled** (in `src/`) and **linked**
  (verified by viking in the linked build). See [ledger.md](ledger.md#progress).

The individual tools, their grouping and their status are listed in
[tools.md](tools.md).

## Repository layout

| Path | Content |
| --- | --- |
| `src/` | Reconstructed translation units: one file per class or original source file (e.g. `src/nEnemy/cEm001.cpp`). Matched code only, with no metadata. |
| `wip/` | Work in progress: `wip/<module>/func_<addr>.cpp`, one function per file, each with a structured header. The directory is the queue. |
| `include/` | Type and function declarations. Each type is declared once. |
| `config/` | The ledger (`config/<module>/`), the compiler pin (`toolchain.json`) and tool configuration. |
| `tools/` | Project tooling. Python tools are stdlib-only. |
| `tests/` | Unit tests, one directory per tool (`tests/<tool>/`). |
| `lib/` | Submodules providing declarations (nnsdk, NintendoSDK-NEX). |
| `baserom/` | The contributor's own copy of the game, plus all derived output (`baserom/work/`) and the Ghidra project (`baserom/ghidra/`). Git-ignored. |

**Modules** (`<module>` in `wip/` and the `src/` subdirectories) come from symbol
evidence: the DTI namespace and prefix map and the 3DS CRO module names. A function
with no evidence stays unassigned.

## Gates and diffs

Two gates verify the code at different layers.

- **bytegate** (`bytegate.py`) is the authority for every function. It compiles
  one source file, extracts the function by symbol, resolves branch and literal-pool
  relocations from the object, and byte-diffs the result against the reference. The
  verdict is pure byte math, recomputed on every run and never stored. It also reports
  closeness (length delta, differing words). Every comparison needs the verified
  instruction-plus-pool extent; a missing extent or a length mismatch fails.
- **viking `check`** (our AArch32 fork of open-ead/viking) is the outer loop. It
  compares the fully linked build instruction by instruction, resolving calls and
  data references symbolically, and tracks per-function status and progress.

**Diffs for humans** come from asm-differ, through viking. It decodes the full
ARMv8-A FP/NEON instruction set and works by symbol; the symbol-less reference gets
its names from viking's function list.

**Reading machine code:** Ghidra, `clang-4 -S`, devkitARM's `arm-none-eabi-objdump`
or capstone.

## Ghidra

- Agents use Ghidra only through the committed headless scripts.
  Humans can also use the GUI (`ghidra-gui.sh`).
- Ghidra's output is a draft. It informs the ledger and the code but never decides
  symbol identity, boundaries, names or the progress denominator.
- Full auto-analysis runs once into a cached project under `baserom/ghidra/`. Later
  work runs targeted scripts against it.
- All output (decompiled C, listings, dumps, logs) goes to `baserom/work/`.

## Environment and pins

The devcontainer and its Dockerfile are the source of truth for the environment.
Pinned versions change only with explicit approval.

| Component | Pin | Purpose |
| --- | --- | --- |
| Base image | `ubuntu:24.04` | |
| clang | `4.0.1`, at `/opt/clang-4.0.1` | The compiler pin ([compiler.md](compiler.md)) |
| libtinfo5 | `6.1-1ubuntu1.18.04.1` | The ncurses-5 ABI clang 4.0.1 links against |
| Ghidra | `12.1.2` | Analysis. The Switch Loader build requires exactly this version. |
| Switch Loader | `1.6.1-c600d05-Ghidra_12.1.2` (full tag) | Loads the game's executable in Ghidra |
| Java | 21 JDK | Ghidra |
| Auxiliary LLVM 20 | apt `clang-format-20`, `clang-tidy-20`, `clang-tools-20`, `clangd-20` at `1:20.1.2-0ubuntu1~24.04.3` | Formatting, linting, AST queries, editor support |
| devkitARM binutils | 2.42 | `arm-none-eabi-objdump`, the reference decoder |
| Python | 3.14, uv-managed | viking |
| Rust | Dockerfile build stage or devcontainer feature | viking fork |

Downloaded artifacts are verified against these SHA-256 hashes in the Dockerfile:

| Artifact | SHA-256 |
| --- | --- |
| clang 4.0.1 tarball | `ca48a4def4cbc9dd6af3f46ce1dc2bd903d26c7ad51387f57884ad1eaa58e42f` |
| Ghidra 12.1.2 | `b62e81a0390618466c019c60d8c2f796ced2509c4c1aea4a37644a77272cf99d` |
| Switch Loader | `0bc6374c11cb7a1275a0eda22184b9b2efe5a9a7e415cc29361c334966c1f477` |

LLVM 20 is the version Ubuntu 24.04 ships, so it is exactly pinnable and moves only
with the base image. If a newer feature is ever needed, the official release tarball
is used, SHA-pinned like clang 4.0.1.

### Toolchain naming

Every invocation names its version, so no tool can pick the wrong compiler.

- `/opt/clang-4.0.1/bin` is not on `PATH`. The compiler is exposed only as `clang-4`
  and `clang++-4`, symlinks in `/usr/local/bin` into the untouched install. The driver
  selects C or C++ mode from the name and finds its resource directory from the real
  executable path.
- The LLVM 20 packages install only versioned names (`clang-20`, `clangd-20`, …).
- Tools read the compiler's absolute path from `config/toolchain.json` and the
  auxiliary tools' names from one config value.
- The devcontainer sets `clangd.path = clangd-20`.

clang 4.0.1 only compiles. Formatting and AST checks never influence code generation,
so using a different LLVM for them is safe.

### Submodules

Submodules are pinned to a commit.

| Path | Content |
| --- | --- |
| `tools/nx2elf` | NSO → ELF converter. Contributors build it locally with g++ and make. |
| `lib/nnsdk` | `nn::` declaration headers, also consumed by NEX |
| `lib/NintendoSDK-NEX` | NEX headers, added when online code needs them |
| `tools/viking` | Our AArch32 fork of viking |

## External projects

### Dependencies

- **open-ead/viking** (MIT). Python package with a Rust core, providing `check`
  (relocation-aware verification), `listsym`, `progress`, `decompme` (decomp.me
  scratch upload), `setup` and `fl` (function lists). We maintain an AArch32 fork.
  Its architecture-specific code is about 900 lines; the function lists, progress,
  decomp.me upload and CLI are architecture-independent.
- **shuffle2/nx2elf.** Converts our target unmodified into ELF32 (EM_ARM, EABI v5),
  with the correct build ID, a full `.dynsym`, `.rel.dyn`, `.rel.plt`, and the import
  stubs rebuilt as `.plt` + `.got`/`.got.plt`. It has no license file, so it is used
  only as a submodule and never vendored.
- **open-ead/nnsdk.** Community-written `nn::` headers (about 200 across 35
  namespaces), the declaration source for compiling game code. It has no license file:
  consume it and contribute upstream, never copy files in. Points to check per use:
  - The headers target AArch64. Prototypes carry over, but structs with pointer or
    `size_t` members lay out differently under ILP32, and `size_t` mangles as `j`
    (`unsigned int`) here rather than `m` (`unsigned long`). Our import table's
    mangled names are the ground truth.
  - The headers follow newer SDKs than our 4.4.2; verify each signature against the
    import table.
  - `nnmusl.h` describes BotW-family musl. libc-adjacent declarations are written here.
- **open-ead/NintendoSDK-NEX.** A decompilation of the same library MHGU embeds, used
  for headers and reference. It targets NEX 4.1.2 (SMO 1.0.0) while MHGU embeds 4.4.0,
  and Switch NEX is built with LTO, so its objects do not map 1:1 onto ours. It has no
  license file. Further NEX references: The Binding of Isaac: Afterbirth+ ships a
  debug NEX 4.0.2, and Minecraft Wii U carries NEX 3.9.1/3.10.0 symbols without LTO.

pia 5.2.15, MHGU's P2P networking layer, has no known public decompilation.

### Name and data sources

- **morerokk/MHGURecomp** (MIT). A static recompilation of MHGU to C, built for our
  exact target. Useful parts: `tools/lifter.py` and `neon.py` (a second AArch32 + VFP +
  NEON semantics implementation for cross-checking), `runtime/services/` (`nn::`
  semantics) and `docs/research/` (MHGU struct semantics).
- **Fexty12573/forge** (MIT). An MHGU modding framework (a devkitARM/GCC homebrew `subsdk`)
  with internal data-structure hints.

### Conventions and prior art

- **lemiur's `decomp-code-rules`** (CC BY 4.0): the two laws, rule tiers, the
  fakematch catalogue and two-number progress reporting. Adapted text is attributed.
- **OdysseyDecomp**: the closest Switch analog (C++, upstream clang, devcontainer,
  per-function metadata).
- **open-ead/sead**: upstream clang matching Switch code, isolating the exceptions
  behind `MATCHING_HACK_NX_CLANG`.
- **Lego City Undercover decomp**: third-party Switch C++ decomp with a pinned clang
  distribution.
- **open-ead/nnware**: contribution guidelines (no inline asm for matching, no
  disassembly in code or commits, human review before PRs, small PRs, AI disclosure).
- **pret, zeldaret**: matching-decomp structure and naming conventions.
- **sm64ds-decomp**: automated-pipeline design, honesty rules for progress numbers.
- **sotn-decomp**: `tools/` layout and diff integration.
- **ssbu-decomp**: documenting code that resists stock clang.
- **decomp.me**: shared single-function scratchpads.
