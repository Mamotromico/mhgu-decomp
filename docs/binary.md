# The game's executable

Facts about the target binary: which build it is, how it is laid out, what it
contains, and how its imports and relocations work. Compiler identification is in
[compiler.md](compiler.md).

Addresses are ledger addresses (image base `0x60000000`) unless stated otherwise.

## Target build

The target is the game's executable (`main` in ExeFS) from the **latest title update**.

| Field | Value |
| --- | --- |
| Content meta | `Patch`, version `262144`, `OriginalId 0x0100770008dd8000` |
| ExeFS `main` SHA-256 | `b3935415…645ef` |
| ExeFS `main` size | 14,291,042 bytes |
| Module ID | `FB08F1D20FD1204F…` |

The update is the most recent released code, and it was built with the same toolchain
as the base game:

- Both builds carry the same SDK version strings.
- An aligned `.text` diff shows 81.25% byte overlap, and its insertions minus deletions
  (+12,756 bytes) equal the file-size difference exactly. The update is an incremental
  patch over the same codebase.

MHGURecomp requires the same build (same module ID).

## Architecture

**AArch32, ARM mode only** (`ARM:LE:32:v8`), image base `0x60000000`. Sources:

- NPDM metadata: `Is64BitInstruction: false`,
  `ProcessAddressSpace: AddressSpace32BitNoReserved`.
- The Switch Loader's MOD0 heuristic selects `ARM:LE:32:v8`.
- nx2elf produces ELF32 / EM_ARM / EABI v5.
- All `.init_array` entries are even: there is no Thumb code.

The hardware is the Tegra X1 (Cortex-A57 cluster). The floating-point and NEON
feature set it implies is covered in [compiler.md](compiler.md).

## SDK and build environment

- **NintendoSDK 4.4.2.** Build-path strings read
  `D:/NX_SDK/NintendoSDK-4_4_2/…` (a Windows host), with the SDK configuration
  `NX-NXFP2-a32`. The `4.4.1 (v67371264)` value in the program NCA header is the
  separate *SdkAddon* field.
- The embedded NEX build is dated 2018-01-17.
- The executable has no ELF `.comment` section, so no compiler version string
  survives.
- It contains ARM EHABI unwind tables and RTTI.

## Memory map

The executable has three segments (`.text`, `.rodata`, `.data`) and `.bss`. Ghidra's
Switch loader splits the read-only and data segments into blocks at the dynamic
table's entries; the inventory exports that block table (`inventory.blocks.tsv`), and
the ledger reads it. Content blocks, the game image the ledger partitions (end
exclusive):

| Block | Start | End |
| --- | --- | --- |
| `.text` | `0x60000000` | `0x613f1dec` |
| `.rodata` | `0x613f2000` | `0x613f206c` |
| `.rodata.1` | `0x61550ccb` | `0x6172e6fa` |
| `.data` | `0x6172f000` | `0x61837f28` |
| `.data.1` | `0x61837fd8` | `0x61838000` |
| `.bss` | `0x6184b000` | `0x62146788` |

Ghidra's `.text` block is one byte longer than the segment (to `0x613f1ded`); the
ledger's `.text` partition ends at the PLT, so the byte is never an entry.

Metadata blocks, the dynamic-linking structures, sit between them: `.rel.dyn`,
`.rel.plt`, `.hash`, `.gnu.hash`, `.dynsym` and `.dynstr` in the read-only segment;
`.dynamic`, `.got.plt`, `.got` (`0x61838ae8` to `0x61848900`) and `.init_array` in the
data segment.

### ELF view (nx2elf)

nx2elf converts the executable unmodified. ELF virtual address = ledger address −
`0x60000000`.

- The first `0x288` bytes of the text segment become `.init`; `.text` proper starts at
  `0x288`.
- `.plt` is at `0x13efd44`, `.got` at `0x1838af0`, `.init_array` at `0x1848900`.
- `.rel.dyn` holds about 171k `R_ARM_RELATIVE`, 1.3k `R_ARM_ABS32` and 11
  `R_ARM_GLOB_DAT`; `.rel.plt` holds 695 `R_ARM_JUMP_SLOT`.
- `.ARM.exidx` is not carried into the ELF. Tools read it from the original
  executable (see [Function boundaries](#function-boundaries)).

## Function boundaries

The executable carries no symbol table for its own functions. Function starts come from
five kinds of evidence in the binary; no one of them is complete.

| Evidence | What it gives | What it misses |
| --- | --- | --- |
| `.ARM.exidx` | Function starts written by the compiler | Functions whose unwind data equals their predecessor's |
| `R_ARM_RELATIVE` targets in `.text` | Every function whose address is stored in data: vtable slots, function-pointer tables | Functions only called or tail-called |
| `bl` targets | Every directly called function | Functions only reached through pointers |
| Tail-branch targets | Functions reached by a `b` from another function | Branches decoded from literal-pool words, unless the code is followed |
| Exported `.dynsym` symbols | The few functions the module exports | Everything else |

How they combine into the ledger's boundaries is in
[ledger.md](ledger.md#function-boundaries).

### Collected starts

`tools/nso/function_starts.py` combines the evidence (its rules are in its
docstring). On the current executable it finds 72,048 starts below the PLT:

| Evidence | Starts | Only this evidence |
| --- | ---: | ---: |
| `.ARM.exidx` | 49,215 | 12 |
| Relocation targets | 42,978 | 16,525 |
| Exports | 17 | 3 |
| `bl` targets | 22,630 | 3,840 |
| Tail-branch targets | 11,187 | 1,488 |
| Computed addresses | 44 | 6 |

- The module header at the start of `.text` (a zero word, the `MOD0` offset, then the
  `MOD0` block, `0x60000000`–`0x60000024`) holds no code. No start lies before its end,
  and there is no entry branch: `_init` is the first function.
- All 6,020 jump tables reached in the code resolve.
- Every function of the seeded donor analysis (`donors:/mhgu/main.nso`, 70,624 below
  the PLT) is among the starts. The 1,425 further starts each follow a literal-pool
  word, a return or an unconditional branch: functions that analysis had folded into
  a neighbour, mostly tail-call targets.
- About 23,030 `b`s directly follow an epilogue that restores `lr`. All but 54 target
  a start found otherwise; those 54 name 44 functions inside their caller's range.
- A tail call from a function that never saves `lr` is a plain `b` and cannot be told
  from an internal branch. Sampled candidates of that shape were all internal.

### `.ARM.exidx`

The ARM exception-handling index. Its presence shows the game was built with unwind
tables.

- **Location.** The `MOD0` header's `eh_frame_hdr` fields delimit it: `0x616beda4` to
  `0x6171efa4`, inside `.rodata.1`. It is not reachable through the dynamic section.
- **Format.** 49,216 8-byte entries. Word 0 is a PREL31 offset to a function start.
  Word 1 is `EXIDX_CANTUNWIND` (`1`), an inline compact unwind description (top bit
  set), or a PREL31 pointer into `.ARM.extab`.
- **Coverage.** All entries point into `.text`. The first entry covers the whole PLT
  (`0x613efd44`, its header) and is `EXIDX_CANTUNWIND`; the other 49,215 are sorted by
  address, from `0x60000024` to `0x613efc78`.
- **Merged entries.** The linker drops an entry whose unwind data equals the previous
  entry's (GNU ld merges adjacent entries; lld removes duplicate per-function
  `.ARM.exidx` sections, which is the same under `-ffunction-sections`). No two
  adjacent entries in the executable carry identical unwind data. A run of
  neighbouring functions with the same unwind data, typically small leaf functions,
  shares one entry, so an entry marks the start of a run, not necessarily of a single
  function.
- **Precision.** clang 4.0.1 does not split functions into hot and cold parts, so every
  entry is a real function start.

### Relocation targets

The executable is position-independent, so every code address stored in data carries
an `R_ARM_RELATIVE` relocation in `.rel.dyn`; its target is the word's in-place value.
This list is exact. All 42,979 distinct targets in `.text` are 4-byte aligned and
referenced from `.data`. One is the start of `.text` itself, a pointer to the module
header; the other 42,978 are function starts. Of them, 13,828 are starts that neither `.ARM.exidx` nor
Ghidra's analysis reports: mostly tiny virtual functions such as one-instruction
`b target` thunks, empty `bx lr` bodies and `return constant;` methods.

Function addresses taken inside code leave no relocation: the code loads a PC-relative
offset from its literal pool and adds the PC. Those sequences have to be decoded.

### Calls and tail branches

`.text` is ARM (A32) only, with fixed 4-byte aligned instructions, and at about 20 MB
it is within `bl` range throughout, so the linker inserted no branch veneers.

- **`bl` targets** are function starts.
- **Tail calls** are unconditional or conditional `b` instructions, or `bx` through a
  register, taken after the stack pointer is restored to its entry value. A tail call
  can target the immediately following function, even inside a merged `.ARM.exidx`
  run. Returns take
  several forms (`bx lr`, `pop {…, pc}`, `ldm`) and can be conditional, so a return
  does not by itself end a function.
- **Frames can end early.** A function can restore its saved registers and `lr`
  partway through, then go on without a frame, branching inside itself and ending in
  its own tail call. Code after an epilogue is therefore not necessarily the end of
  the function.
- **Literal pools** sit between functions, and a pool word can decode as a branch. A
  branch counts only when it is reached by following the code from a known start.

## Contents

### Statically linked libraries

Identified from version-tag strings in `.rodata`:

| Component | Version | Evidence |
| --- | --- | --- |
| NintendoSDK-NEX | 4.4.0 AGQ (2018-01-17) | `SDK MW+Nintendo+NEX-4_4_0-AGQ`, `ead-p2p` build path |
| pia (P2P networking) | 5.2.15 | `SDK MW+Nintendo+Pia{Common,Inet,Local,Transport}-5_2_15` |
| libcurl (SDK port) | SDK 4.4.2 | `SDK MW+Nintendo+NintendoSDK_libcurl-4_4_2-Release` |
| libc++ / libc support | clang 4.0.1 era / SDK | Unlabeled |

`.rodata` also holds 76 NEX OnlineCore/RendezVous assert paths. It holds no Capcom
source paths.

Everything else in `.text` is Capcom's code: MHGU game logic and MT Framework.

### Imports

The dynamic symbol table has **761 undefined symbols** (757 global, 4 weak), 527 of
them in `nn::`. The rest are `movie::`, `nv::`/NVN, `nnssl*`, `__aeabi_*`, and parts
of libc, libm and libc++ (including `__nnmusl_*`).

All of them resolve at load time from the separate SDK modules shipped with the game.
The `nn::` service implementations are therefore outside the executable, and the
import table gives their exact mangled names.

## Imports, PLT and GOT

The executable has no section headers. `MOD0` (magic at `.text + 8`) gives the
offset of `.dynamic`, and the dynamic table gives the rest: `DT_REL`, `DT_JMPREL`,
`DT_SYMTAB`, `DT_STRTAB`, `DT_PLTGOT`, `DT_INIT_ARRAY`. Its addresses are
module-relative, i.e. ledger address − `0x60000000`.

### Import stubs

`.text` ends with the PLT: a 20-byte header at `0x613efd44`, then **695 twelve-byte
stubs** from `0x613efd58` to the end of `.text`. Every stub has the same shape:

```text
add  r12, pc, #0x400000    ; page step
add  r12, r12, #imm        ; page offset
ldr  pc, [r12, #imm]!      ; load the GOT slot into pc
```

Each stub jumps through one GOT slot, and each slot's `R_ARM_JUMP_SLOT` relocation
names its import. That gives an exact import → stub map. Code calls an import with a
`bl` to its stub.

The stubs are linker output. No source compiles to them: their bytes encode the
stub's distance to its GOT slot, which the linker chose. They are not ledger entries;
the ledger's coverage of `.text` ends where the PLT begins.

### GOT slots

- **Import slots** (706): 695 filled by `R_ARM_JUMP_SLOT` (functions, one per stub) and
  11 by `R_ARM_GLOB_DAT` (data). The other 55 imports never receive a slot.
- **Internal slots** have no relocation; the static link resolved them. Each holds the
  address of an object in the executable.

`R_ARM_ABS32` patches data words such as vtable entries, and `R_ARM_RELATIVE` carries
no symbol. Neither fills a GOT slot.

### Address references in code

`.text` carries no relocations of its own, so the NSO's decompressed `.text` is
byte-identical to the loaded block (checked against a Ghidra memory dump; the loader
only pads the block end) and the gate reads its reference straight from the NSO. Code reaches global data through literal-pool
words holding PC-relative GOT offsets (`R_ARM_GOT_PREL`): the linked word is
`GOT(symbol) + addend − P`, where the addend is the word's in-place value. Verifying
such a word therefore needs the slot → symbol map. An internal slot is named by the
object whose address it holds.

## Linking

A conventional link cannot reproduce this image. The executable is
position-independent, so every `R_ARM_GOT_PREL` in a compiled object makes the linker
allocate a GOT slot at an address of its choosing. Neither GNU ld nor lld reproduces
the original slot assignment: ld places `.got.plt` directly after `.text`, while the
original has it at `0x61838000`.

A byte-identical image is therefore built by substitution: the original's layout,
with each matched function's compiled bytes placed at its own address and its
relocations resolved against the original's GOT.

## `__LINE__`

Capcom's code does not embed `__LINE__`, so **source layout does not affect the bytes
of game code**.

- Capcom's asserts are compiled out of the release build. `.rodata` holds no Capcom
  source paths.
- Every call site that passes a line number belongs to third-party code:
  - **NEX OnlineCore:** about 750 sites in about 510 functions, `0x6122xxxx`–
    `0x613xxxxx`, in the form `f(file, line, 0xE00000xx, 0)`.
  - **Nintendo's curl port:** all 17 calls to `nndetailDiagAbortFormatImpl`, at
    `0x613d75xx`–`0x613d84xx`.
- Within each file the line values rise monotonically, as real line numbers do.
- **Headers inlined into game code count too.** Three Capcom sites (`0x60816xxx`)
  inline NEX `InstanceTable.h` line 71.

Consequences:

- Reconstructed SDK and open-source code must keep its original line numbers. Each
  assert site is pinned with `#line N`, or with an explicit line constant in the
  reconstructed macro, and those files are excluded from formatting.
- A header inlined into game code must reproduce its line numbers in the same way.

A bare `__LINE__` without `__FILE__` would leave no string behind. There is no
evidence of one, and re-gating would catch any layout dependence.

## Origin signals

The ledger's `origin` (see [architecture.md](architecture.md#origin)) draws on these
facts:

- SDK build-path strings and version tags
- the NEX assert paths
- `__LINE__`-carrying call sites and their address ranges
- imported symbol names
- the link order: each library and each layer of Capcom's code is one or two
  contiguous blocks (see [symbols.md](symbols.md#origin))
- static initializers, which end their object's code. 1,430 of them share one shape:
  three calls to the import named `nn::ldn::MakeIpv4Address`, filling a header's
  namespace-scope constants. They mark object boundaries for assigning units.
