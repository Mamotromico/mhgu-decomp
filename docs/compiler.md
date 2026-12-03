# Compiler

The compiler pin, the evidence behind it, and how the pinned compiler turns source
into the instructions found in the game's executable. Architecture and SDK facts are
in [binary.md](binary.md).

## The pin

```text
clang-4 (upstream clang 4.0.1)
  -target armv8a-none-eabi -mfpu=neon-fp-armv8 -mfloat-abi=hard
  -O2 -fomit-frame-pointer -fPIC -fno-exceptions -fno-rtti
  -ffreestanding -std=c++1z
  -mllvm -pre-RA-sched=source
```

`config/toolchain.json` is the single source of these flags. It also adds:

- `-isystem` paths for the libc++ headers shipped with clang 4.0.1 and picolibc's C
  headers, plus `-D_LIBCPP_HAS_NO_THREADS` (the bare-metal target has no thread API).
  Headers and that define do not change generated code.
- `-ffunction-sections -fdata-sections`, so the gate can extract each function by
  symbol.

Notes on the flags:

- **C++17.** Imports are `nn::` C++ APIs in Itanium mangling. Source is C++ written
  with C-style bodies; C++ features appear where the original used them.
- **`-fno-rtti`.** Only SDK code in the executable carries RTTI; no game class has a
  type-name string.
- **`-mfpu=neon-fp-armv8 -mfloat-abi=hard`** is the Cortex-A57 AArch32 feature set
  with the hard-float ABI. See [Floating point](#floating-point).
- **No `-mcpu`.** The target triple and `-mfpu` define the instruction set; `-mtune`
  has no effect on this backend.
- **`-mllvm -pre-RA-sched=source`** is a hidden backend option. It selects the
  SelectionDAG scheduler that reproduces the original's instruction order. It is a
  reproduction device and says nothing about the flags the vendor used.

## What the pin is

The original was built with NintendoSDK's own toolchain, which is not obtainable.
Upstream clang 4.0.1 is a **de facto pin**: the stock compiler and configuration that
reproduce the original most closely.

- Matching Switch decompilations (OdysseyDecomp, Lego City Undercover, sead) build
  with stock upstream clang.
- With the pin, a mismatch is a source problem: the source is changed, never the
  flags.

## Identification evidence

### Passive fingerprint

The executable has no `.comment` section, so no compiler version string survives.
`.rodata` carries the build environment instead: NintendoSDK 4.4.2 static libraries
for AArch32 on a Windows host, and a NEX build from 2018-01. This confirms AArch32,
libc++ and a 2018 build without naming the compiler.

### Structural fingerprint

- ARM (A32) code only, no Thumb.
- Prologues push `{…, r11, lr}` with **no frame pointer**; `r11` is an ordinary
  callee-saved register, a clang idiom.
- Constants come from rotated `mov`, `movw`, and literal pools at the end of each
  function.
- Floating point uses VFP, ARMv8-A FP and NEON encodings.

These narrow the field but are shared by GCC and clang at `-O2`/`-O3`.

### Compiler family

Upstream clang releases were compiled against reconstructed functions and
byte-compared:

- clang 3.9.1 reproduced a 28-byte struct copy exactly, establishing the clang family.
- On 40 functions that clang 4.0.1 matches, GCC 13.2 (devkitARM) reproduces 1, under
  either float ABI.
- `-O2` and `-O3` produce identical code for this corpus.

### Version: clang 4.0.1

clang 4.0.0 and 4.0.1 produce identical code, as do 5.0.0 and 5.0.1. Between the two
release lines, **4.0.1 reproduces three code-generation behaviours that 5.0.1 cannot**:

- **`bfc` for bitfield clears.** The original uses `bfc` even where the mask also fits
  a `bic` immediate. 4.0.1 does the same; 5.0.1 emits `bic`. 4,173 functions contain
  `bfc`, and 3,379 of them use only BIC-encodable masks.
- **If-conversion of small blocks**, predicated as the original does.
- **Load and zero-constant scheduling** in the original's order.

Four probe functions built around these behaviours (`613d733c`, `60553a4c`,
`60082510`, `6122c168`) byte-match under 4.0.1 and under no 5.0.1 configuration.
In previous experiments, 4.0.1 matched 2,354 of the 2,376 functions that had matched
under 5.0.1 (99.1%).

clang 6 and later are outside the 2018 build window; SDK toolchains freeze well before
a title ships.

### Floating point

The original contains instructions VFPv4 cannot encode:

- **ARMv8-A FP:** `vseleq`/`vselgt`/`vselge`, `vmaxnm`/`vminnm`, `vrintm`/`vrinta`,
  `vcvtp` — about 2,946 instruction words in about 1,041 functions.
- **NEON:** `vmax`, `vmin`, `vdup`, `vld1` in about 318 functions.

About 1,259 functions (2.93%) need `-mfpu=neon-fp-armv8`, the Cortex-A57 AArch32
feature set.

The original uses the **hard-float ABI**: `float` arguments and return values travel
in VFP `s` registers. clang's default for this target is soft-float (integer
registers `r0`–`r3`), which produces different code at every float boundary. A
softfp build cannot emit the original's `vstr`/`vmov` sequences, so no source change
compensates; `-mfloat-abi=hard` reproduces them, and integer-only code is unaffected.

### Hardware

The Switch's SoC is the Tegra X1 (T210): 4× Cortex-A57 + 4× Cortex-A53, with
applications running on the A57 cluster.

## Configuration search

About 170 profiles were tested on clang 4.0.1 against the functions matched in
previous experiments, covering:

- scheduling (`-pre-RA-sched`, `-misched*`, post-RA scheduling)
- if-conversion (`-disable-ifcvt-*`, `-ifcvt-limit`, `-early-ifcvt-limit`,
  `-ifcvt-fn-*`)
- tail duplication and merging (`-disable-tail-duplicate`, `-tail-dup-*`,
  `-tail-merge-*`)
- unrolling, inlining, GVN, LICM, CodeGenPrepare, register allocation, the
  vectorisers
- `-O1`, `-Os`, `-Oz`

`-pre-RA-sched=source` alone is the best profile. Options that change if-conversion
or tail handling make many previously matched functions stop matching:

| Option | Previously matched functions lost |
| --- | --- |
| `-disable-ifcvt-simple` | 156, including the common `if (c) return X;` guard |
| `-disable-ifcvt-simple-false` | 92 |
| `-tail-merge-size<=1` | 110 |
| `-disable-tail-duplicate` | net 64 (2,354 → 2,290 matched) |

The flags used by other projects were also tested: SSBU (`-fno-common`,
`-fno-short-enums`, `-mno-implicit-float`, `-fno-strict-aliasing`,
`-fno-slp-vectorize`, and its ~56 `-mllvm` fuzzing candidates), OdysseyDecomp and
Lego City (`-O3`, `-mno-implicit-float`, `-fno-strict-aliasing`), sead
(`-fno-strict-aliasing`), and forge's AArch32 flags (`-march=armv8-a+crc+crypto`,
`-mtune=cortex-a57`, `-fno-threadsafe-statics`, `-fno-unwind-tables`). None improves on
the pin; most produce identical objects.

## Code-generation behaviour

How the pinned compiler responds to source. These are diagnostics for reading a
mismatch, not recipes: the source must still be plausible original code under the
[workflow rules](workflow.md).

### If-conversion

clang 4.0.1's if-converter predicates a small block whenever it estimates that
predication is cheaper than branching. LLVM's `isProfitableToIfCvt` charges a branch
`1 + MispredictionPenalty/10` against the predicated block's cycles, so a
two-instruction block containing a 4-cycle load counts as profitable even at branch
probability 1.

For a bounds-checked access such as `if (i > 7) return 0; return a[i];`, this means
clang predicates the access and the return together. Where the original instead
returns early with a conditional `bx lr` and runs the access unconditionally, the
source differs from that form.

Simple leaf guards such as `if (c) return X;` are predicated by both the original and
clang 4.0.1.

LLVM cannot predicate inline assembly, so an empty barrier
(`asm volatile("" ::: "memory")`) inside a block forces a branch where the original
compiler was free to predicate. A match that depends on a barrier is not a
reconstruction, which is why every non-binding `asm` is banned.

### Scheduling

- The SelectionDAG scheduler decides the order of independent operations. Reordering
  statements in the source does not change it.
- Source cannot name registers. Register assignment follows from data flow and from
  the order in which values are computed.

### Control-flow form

The form of a condition can change the control-flow graph. In a search loop,
`if (e == 0) continue; if (…) return e;` compiles to a different CFG than
`if (e != 0 && …) return e;`. A reconstruction reproduces the original's control
flow, not only its semantics.

### Memory access

- **Typed loads.** clang cannot assume alignment through a `char *`, so
  `__builtin_memcpy(&w, p, 4)` from a `char *` becomes four byte loads. A word load in
  the original comes from a typed access.
- **Pre-indexed writeback** (`ldr rX, [rY, …]!`) computes an address, uses it and
  writes it back in one instruction. clang emits it only when the source updates the
  pointer and then uses the updated pointer again; if the update is dead, clang drops
  the writeback. A post-indexed form (`[rY], #imm`) advances the pointer after the
  access.
- **Block copies.** For a 16-byte copy under NEON, clang emits `vld1`/`vst1`; the
  original uses integer `ldm`/`stm` in some functions.
- **Narrow types.** Incrementing or decrementing a narrow value in place
  (`unsigned char x = field; x--;`) compiles differently from arithmetic on the field
  in a wider type, because it avoids the masking combine.

### Bit operations

| Instruction | Source form |
| --- | --- |
| `rbit` | `__builtin_arm_rbit(x)` (one argument) |
| `ubfx` / `sbfx` | Shift-and-mask expressions, or a bitfield member read |
| `bfi` | A mask-merge, or a bitfield member store |
| `bfc` | Storing 0 to a bitfield member |
| `rev16` | A byte swap of a 16-bit value |
| `revsh` | `(short)__builtin_bswap16(x)` |

There are no `__builtin_arm_bfc`, `__builtin_arm_ubfx` or `__builtin_arm_sbfx`
builtins.

## Changing the pin

Any change to the compiler or its flags goes through `revalidate.py`. It recompiles
every file in `src/` under a candidate profile (`--toolchain`), gates every function
they define, and exits non-zero if any stops matching. There is no accepted-residual
list: a function that does not match belongs in `wip/`, not `src/`. `--clang PATH` tests an unpacked compiler
before the devcontainer is rebuilt.

A pin change also needs explicit approval from the project owner.
