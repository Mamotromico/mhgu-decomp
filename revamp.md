# MHGU Decomp — Revamp Plan

**Status: draft.** This is the plan for restarting the project on readability-first
principles. It is the roadmap for the rebuild. Its durable parts move into a rewritten
`AGENTS.md`, a new `CONTRIBUTING.md`, and a consolidated `docs/` (see
[Documentation](#documentation)).

---

## Why restart

The first pass optimized for agent cost per byte match. That produced:

- **Fakematches.** Fixed-offset bodies such as `*(float *)((char *)v + 0x5c)` byte-match
  but cannot be what the original source looked like. The loop's own templates
  (`masked-pointer-add`, `masked-pointer-float`) taught this pattern.
- **Readability deferred indefinitely.** "Byte-match first, readability at ~90%" meant
  never, in practice.
- **No type or symbol groundwork.** Functions were decompiled one by one with no data
  model, so every access was an anonymous offset.
- **No contribution surface.** The tooling and ledger were built for a solo automated
  workflow.

## Principles

> **Readability comes first; byte matching is the validation.**

1. **The binary is the final arbiter.** Byte-matching remains the standard.
2. **Identical bytes alone are not a match.** A match that breaks the typing or
   readability rules does not count, even if the bytes agree.
3. **Typed members, never fixed offsets.** Each type is declared once. Fixed offsets
   are the leading cause of fakematches, and they slow matching down: good typing
   enables pattern recognition.
4. **Symbols and data model before decompilation.** Names and types come from donor
   builds (see [Prerequisite work](#prerequisite-work--symbols-and-data-model)). Functions are decompiled
   against them, never against anonymous offsets.
5. **Built for outside contributors from day one.** The repo is public, licensed
   **GPL-3.0** (copyleft, chosen deliberately), and its docs and workflow assume
   contributors other than the owner.

These principles come largely from the r/decomps open letter to matching-decompilation
developers and from lemiur's `decomp-code-rules`.

---

## Scope: game code only

**The project decompiles and byte-matches only Capcom's code**: MHGU game logic plus
Capcom's framework (MT Framework). This is also the code MHGU shares with MHXX, the 3DS
games and other Capcom titles, which is where the community value lies.

Library code statically linked into the game's executable is classified and excluded from the progress
denominator. It is filled in from outside sources, never decompiled first.

### What is in the game's executable

Library inventory, from version-tag strings in `.rodata`:

| Component | Version | Evidence | Fill-in source |
| --- | --- | --- | --- |
| NintendoSDK-NEX | 4.4.0 AGQ (2018-01-17) | `SDK MW+Nintendo+NEX-4_4_0-AGQ`, `ead-p2p` build path | open-ead/NintendoSDK-NEX |
| pia (P2P networking) | 5.2.15 | `SDK MW+Nintendo+Pia{Common,Inet,Local,Transport}-5_2_15` | none known |
| libcurl (SDK port) | SDK 4.4.2 | `SDK MW+Nintendo+NintendoSDK_libcurl-4_4_2-Release` | upstream curl, version-identified |
| libc++ / libc | clang-4.0.1 era / SDK | unlabeled, statically linked | upstream libc++; SDK libc via the community |

- **The `nn::` service APIs are not in the executable.** It has 515 unique imported symbols:
  343 `nn::` (fs, hid, audio, account, socket, nifm, ldn, friends, web, swkbd, bcat,
  pctl, ec, aoc, oe, vi, time, codec, crypto, os, …), plus `movie::`, `nv::`/NVN,
  `nnssl*`, `__aeabi_*` and parts of libc/libm/libc++ (including `__nnmusl_*`). All of
  them resolve at load time from the separate **subsdk modules** shipped with the game.
  - Those implementations are out of scope by construction: they live in separate
    binaries.
  - The SDK code inside the executable is NEX, pia and curl, plus libc/libc++ support code.
  - The import stubs are exactly this boundary, and the import table gives real `nn::`
    names for free.

### Fill-in order for non-game code

A *similar* library can never byte-match; botw-lib-musl showed this, since its bytes
are wrong by construction. The order is:

1. **Upstream source for open components** (curl, libc++). Identify the version,
   compile it with the pin and byte-verify it. No decompilation.
2. **Community matching decomps for Nintendo code** (NEX, `nn::`).
3. **Only if a full-binary link becomes a goal** and nobody has matched the remainder:
   decompile it ourselves, or link objects extracted from the contributor's own
   baserom at build time. These objects are never committed.

The near-term definition of done is a per-function byte match on game code, not a
full-binary link.

### Classification

The ledger carries a classification axis: **game / sdk / oss / unknown**. It feeds the
progress denominator (game code only) and the model-loop queue. Classification is part
of the prerequisite work. The classifiers are:

- SDK build-path strings and version tags
- assert-path strings (MHGU's `.rodata` holds 76 OnlineCore/RendezVous assert paths)
- `__LINE__`-carrying call sites (see [`__LINE__`](#__line__))
- imported symbol names

---

## The target binary

These facts are verified and survive the restart unchanged. The full compiler evidence
is in `docs/compiler-identification.md`.

### Build and architecture

- **Target build:** the game's executable from the latest title update. Its module_id
  `FB08F1D20FD1204F…` is also the build MHGURecomp requires.
- **Architecture:** AArch32, ARM mode only (no Thumb), `ARM:LE:32:v8`, image base
  `0x60000000`. NPDM metadata, the Switch Loader's MOD0 heuristic and nx2elf all agree.
- **SDK:** NintendoSDK **4.4.2**. Build-path strings read `D:/NX_SDK/NintendoSDK-4_4_2/…`.
  The often-quoted `4.4.1 (v67371264)` is the *SdkAddon* component, a different field.
  The config string `NX-NXFP2-a32` is present in all four Switch builds.
- **Memory map:**

  | Block | Start | End |
  | --- | --- | --- |
  | `.text` | `0x60000000` | `0x613f1dec` |
  | `.rodata` | `0x613f2000` | `0x613f206c` |
  | `.rodata.1` | `0x61550ccb` | `0x6172e6fa` |
  | `.data` | `0x6172f000` | `0x61837f28` |
  | `bss` | `0x6184b000` | `0x62146788` |

- **Function boundaries:** `.ARM.exidx` has an 8-byte PREL31 unwind entry for every
  compiled function, located via the module's dynamic section. It seeds and validates
  the ledger partition, rather than relying on Ghidra body spans alone. (MHGURecomp's
  `tools/gen.py` discovers functions the same way.) It also proves the game was built
  *with* unwind tables, which matches the pin's lack of `-fno-unwind-tables`.
- **ELF view (nx2elf):** ELF vaddr = ledger address − `0x60000000`.
  - The first `0x288` bytes of the text segment become `.init`; `.text` proper starts
    at vaddr `0x288`.
  - `.plt` is at `0x13efd44`, `.got` at `0x1838af0`, `.init_array` at `0x1848900`.
  - `.rel.dyn` holds 171k `R_ARM_RELATIVE`, 1.3k `R_ARM_ABS32` and 11 `R_ARM_GLOB_DAT`.
  - `.ARM.exidx` is not carried into the ELF; our tools read it from the original executable.
- **Import stubs:** `.plt` is a 20-byte PLT0 header plus 695 stubs, all in the standard
  three-instruction shape (`add r12, pc, …; add r12, r12, …; ldr pc, [r12, …]!`).
  - All 695 join slot → `.rel.plt` to a symbol name, so `import-stub` ledger rows are
    built from relocations, with real names.
  - `importstub.py` still re-derives their bytes from that input.
  - Reproduced stubs are counted in their own `built_stub` bucket, because a derived
    stub is not decompiled code.
  - Stubs are outside the game-code denominator and never enter the model queue.

### Compiler pin

```text
clang 4.0.1 -target armv8a-none-eabi -mfpu=neon-fp-armv8 -mfloat-abi=hard \
            -O2 -fomit-frame-pointer -fPIC -fno-exceptions -fno-rtti \
            -ffreestanding -std=c++1z -mllvm -pre-RA-sched=source
```

- **Upstream clang 4.0.1 is a de facto pin, not the vendor's toolchain.** The real
  NintendoSDK compiler is unobtainable, and no stock configuration matches all seven
  probes, which points to a non-stock AArch32 backend.
  - It matched 2,354/2,376 (99.1%) of the previously matched corpus.
  - 22 accepted residuals are pinned in `config/main/revalidate-known-residuals.tsv`.
  - A sweep of about 170 configurations found nothing better, so residuals are fixed by
    re-deriving source shapes, never by tuning flags.
- **The compiler-behaviour knowledge survives as diagnostics, not prescriptions:**
  if-conversion residuals, pre-indexed writeback semantics, and typed loads instead of
  `__builtin_memcpy` through `char *`.
- **`revalidate.py` remains the gate for any pin change.**

### `__LINE__`

Capcom's game code does not embed `__LINE__`, so **source layout is not byte-relevant
for game code**.

- **Evidence:**
  - `.rodata` contains no Capcom source paths; Capcom's asserts are compiled out of
    the release build.
  - Every line-carrying call site belongs to third-party code:
    - **NEX OnlineCore:** about 750 sites in about 510 functions, 0x6122xxxx–0x613xxxxx.
      The pattern is `f(file, line, 0xE00000xx, 0)`.
    - **Nintendo's curl port:** all 17 calls to `nndetailDiagAbortFormatImpl`, at
      0x613d75xx–0x613d84xx.
  - Within each file the line immediates rise monotonically, as real line numbers do.
- **Consequence:** reconstructed SDK and open-source code must keep its original line
  numbers. Pin each assert site with `#line N`, or with an explicit line constant in
  the reconstructed macro, and exclude those files from formatting.
- **Headers inlined into game code count too.** Three Capcom sites (0x60816xxx) inline
  NEX `InstanceTable.h` line 71. The NEX reconstruction in `ref/` (27 lines, no
  `__LINE__`) cannot reproduce that as-is.
- **Residual uncertainty:** a bare `__LINE__` without `__FILE__` would leave no string
  to find. There is no evidence of one, and re-gating catches any breakage anyway.

---

## Prerequisite work — symbols and data model

**Goal:** start decompiling with real names, types and module structure already in
place. This work precedes bulk decompilation; early contributors work on types and
tooling. It runs in parallel with the [viking fork](#viking-fork-aarch32).

### Donors

Donor files are supplied locally under the git-ignored `baserom/`.

| Build | `.text` size | Symbols | Role |
| --- | --- | --- | --- |
| **MHXX 1.0 JP** (2017-08) | 0x13a34a0 | **14,635 reflection strings** | **Name donor**: the only reflection-rich Switch build in the family |
| **MHXX final update JP** | 0x13e6618 (~54 KB from MHGU) | 586 (stripped) | **Byte donor**: same SDK build as MHGU |
| **MHGU latest update** (target) | 0x13f1dec | 587 (stripped) | Target |
| **MHX 3DS JP** | ARMv6, n/a | **3,915 CRO symbols** + ~4,011 typeinfo names | **Semantic dictionary** |

- **MHXX 1.0 is a full donor binary, not a symbol map.**
  - Its `.rodata` holds 14,635 unique mangled names (MHGU has 587): MT Framework `DTI`
    reflection names plus `nn::pia`/`nvn` RTTI.
  - These are real classes (`cGUIObject`, `cItemPouch`, `nEnemy`, `sSound`, …) and
    methods with signatures.
  - The namespaces form the game's module map: `nn::` 1356, `nEnemy::` 246, `nvn::` 172,
    `sSound::` 155, `sCollision::` 127, `sEffect::` 69, … They follow a consistent
    `n*`/`s*`/`u*`/`c*`/`a*`/`r*` prefix convention.
- **The DTI-name strip tracks build era, not region.** Everything built after about
  2017 shipped stripped, including MHGU from day one and the late JP updates. 1.0 JP is
  the sole survivor.
- **MHXX 1.0 was built with NintendoSDK 1.4.2**, so the 1.0 → final hop crosses an SDK
  upgrade. SDK-inline-heavy code differs there even where game code does not, so name
  porting across that hop prefers game-code anchors. The final → MHGU hop crosses no
  SDK change.
- **3DS CROs carry true linker symbol tables** (name → address) across 96 modules:
  49 `roEm*` (enemy AI), 26 `roEms*`, 16 `roPlayerQuest*`, plus village, title, result,
  quest and swkbd.
  - They provide full class APIs, including the enum taxonomy (`nShell::`, `nHit::`,
    `MOT_TYPE`), and field asserts such as `em->mEmScale`, `fw->mKabeHeight` and
    `fw->mNoNikuTimer`.
  - CRO0 magic is at file offset 0x80. The CRR is nameless, so main-binary names come
    from the CRO import tables.
- **3DS naming matches the 1.0 strings** (`uBaseModel`, `uFestaChar`, `nEnemy`), which
  confirms the lineage and provides join keys.
- **28 `mParam.*`/`cmnData.*` struct-field strings exist in all Switch builds.** They
  are directly usable MHGU field names, in romanized Japanese (`hokaku` = capture, …).

### How names reach the target

```
MHX 3DS ── semantic DB (names, signatures, fields, enums, hierarchy)
   │  join on class + signature
   ▼
MHXX 1.0 ── name→address map (DTI string → struct → vtable/method xrefs)
   │  same-generation JP code: byte-level function matching
   ▼
MHXX final ── ≈ MHGU code, short hop ──►  MHGU (target)
```

Matching is per function, so every donor pair only adds coverage. Direct 1.0 → MHGU
matching remains the fallback wherever the bridge drops a function.

### Pipeline (`tools/symbols/`)

- [x] Identify and acquire donors
- [ ] Parse CRO/CRR symbol tables (3DS) → semantic name DB (class → methods,
      signatures, fields, enums, hierarchy)
- [ ] Ghidra headless on 1.0: name string → DTI struct → vtable/methods →
      `name → address` map
- [ ] Join the 3DS semantic DB with the 1.0 map on class + signature
- [ ] Normalized byte-signature matcher (masking immediates and pool words) for the
      1.0 → final → MHGU hops, reporting per-hop function match rates
- [ ] Import matched names and class structure into the MHGU Ghidra project
- [ ] Emit the first type headers (`include/`) from the DTI class map
- [ ] Classify the ledger (game / sdk / oss / unknown)
- [ ] Later, if obtainable: MHXX 3DS, for expansion-monster CRO symbols

---

## Code model

### Hard rules

These rules are mechanically checked and gate promotion.

- **Zero tolerance on fixed offsets.**
  - No offset arithmetic into game structures in `src/`.
  - Unknown regions are declared as padding in the type's single header (the
    partial-struct idiom, with `static_assert` on `offsetof`/`sizeof`).
  - Exploration happens in Ghidra or in notes, never in the tree.
  - Human review settles edge cases such as whether the original idiom really was
    `char *`.
- **Types first.**
  - A function is eligible only when every type it touches is declared in `include/`,
    and each type is declared once.
  - Adding a field is a normal part of matching a function and lands in the same PR.
  - Any header change re-gates all of `src/`.
- **Inline assembly.** The only allowed `asm` is a symbol binding on a declarator,
  `... f(void) asm("mangled.name");`, which emits nothing.
  - Everything else is rejected before the gate, including the empty barrier
    `asm volatile("" ::: "memory")`. A barrier only works because LLVM cannot predicate
    inline asm, so it coerces a branch the reference compiler chose freely.
  - Source that matches only because of a barrier is not a reconstruction.
  - Bindings are a last resort. Generated declarations come first: demangled MHXX
    signatures plus forward declarations mangle correctly in most cases. Bindings cover
    only the undeclarable residue: thunks, cross-TU local statics, and names that are
    not identifiers.
  - Placeholder types must be ABI-equivalent, because call-site codegen follows the
    declared signature.
- **No fake code.** No odd temporaries, statement reorders, meaningless
  `if`/`do-while(0)` blocks or signedness games that exist only to coerce bytes.
  - The checker catches the crude cases.
  - Model review flags the subtle ones.
  - The human decides at promotion.

### Ledger

- **State is binary: matched or unmatched.**
  - Matched means the function is in `src/`.
  - There is no stored candidate or reviewed tier. "Generated vs. reviewed" is not a
    ledger state.
- **`kind` is a separate axis from state.** Examples are `function`, `data` and
  `import-stub`; classification (game / sdk / oss / unknown) is a third axis.
- **The ledger is rebuilt from scratch** with `.ARM.exidx` boundaries and reloc-derived
  stubs. Its exact schema is an [open question](#open-questions).
- **Progress reports two numbers**:
  - **matched**: functions in `src/`, the headline figure
  - **bytes matched**: `src/` plus gate-passing `wip/`
- **decomp.dev** remains the progress site. `report.py` emits objdiff Report v2 JSON
  from the ledger.

### Repository layout

- **`src/`** holds **reconstructed translation units**: one file per class or original
  source file (e.g. `src/nEnemy/cEm001.cpp`), as the original was written and as a
  reader wants it. Only matched code lives here, and it carries no metadata.
- **`wip/`** holds one function per file, by address: `wip/<module>/func_<addr>.cpp`.
  This file is the single home for kept code, whether byte-passing but unreviewed, or
  the best readable near miss.
  - Tooling replaces the file only with a strictly closer result.
  - The directory is the queue. Everything in it is open to anyone, and nothing in it
    marks a function done.
- **`include/`** holds the types, each declared once.
- **Modules** come from symbol evidence (DTI namespace and prefix map, 3DS CRO module
  names), never from guesses. A function with no evidence stays unassigned.
- **The bytegate verifies per function** by extracting by symbol, so multi-function TUs
  need no gate change.

### The `wip/` file header

Each `wip/` file starts with a structured comment header. It is the only metadata
store; there is no shared status file, because a shared file conflicts between
contributors and drifts from the files it points at.

```cpp
// wip: func_60501848
// origin: model=small-model-x prompt=77d0… src=41aa…
// review: model=strong-model-y rules=c3e9… src=9f2c… verdict=pass
//   - local v could be named after its field once the type is known
```

- **Lines are hash-bound, never trusted.**
  - Each `origin:` or `review:` line records `src=<sha256>` of the code *below* the
    header. The header itself is excluded from the hash.
  - A mismatched origin hash reads as "modified since generation"; git blame says who
    and when. A mismatched review hash means the review is stale.
  - Hand edits are therefore legal: they can make metadata stale, never wrong.
- **Provenance only.** The header records model, prompt and gate fingerprints. It holds
  no benchmarking fields (tokens, cost, run ids).
- **Gate verdicts are never stored.** Re-gating `wip/` and `src/` is cheap, and it is
  the only source of verdicts and closeness (length delta, diff words). An optional,
  git-ignored local cache may memoize them.
- **Attempt counts and caps** for functions with no kept file live in a git-ignored
  local cache. They are a per-machine spending concern, not project state.
- **The decomp loop's skip set** is exactly `wip/` ∪ `src/`.
- **The validator** (`validate.py`) checks that:
  - the header parses
  - it comes first in the file
  - its hashes are well-formed
  - no header appears in `src/`

  Stale hashes are reported, not failed, because staleness is normal mid-work.
- **The promotion tool strips the header.** The rule checker ignores exactly that
  block.

### Definition of done

**A function is done when it is in `src/`.** Promotion from `wip/` requires:

1. **A byte-gate pass** under the current pin.
2. **Zero hard-rule findings** from the rule checker.
3. **Human sign-off.** The promoting commit is the sign-off (see
   [Contribution flow](#contribution-flow)).

**"Ready for review" is derived, never stored.** A file is ready when it passes the
gate now, the checker is clean, and its `review:` line's `src=` equals the current
code hash. Model review and naming findings are advisory: they order the review queue
but never gate or approve.

### Rule checker

- **Only mechanically checkable rules may gate.** In lemiur's words, *"a rule nobody
  can check turns 'matched' into an argument."*
- **Rule sources (from lemiur's `decomp-code-rules`, CC BY 4.0, adapted text is
  attributed):** the two laws (the bytes win; identical bytes alone are not a match),
  the rule tiers, the fakematch catalogue, and two-number progress reporting. The
  Claude-skill workflow itself is not adopted.
- **Built on `clang-query` / `clang-tidy` / `libclang`** from the auxiliary LLVM 20
  toolchain, not regex. AST matchers reliably catch:
  - fixed-offset access (`*(T*)((char*)p + N)`)
  - any non-binding `asm`
  - `volatile` locals
  - `register`
- **Regex covers only lexical checks:** placeholder or address-like names (advisory,
  lemiur R7), comments, and `#if 0`.
- **Model roles.**
  - The decomp prompt carries only a tiny core of 3–5 lines (the reader test and the
    hard bans), so small, cheap models stay usable.
  - Checker-enforced rules arrive **just in time** as retry feedback: only the rule
    that fired, one line plus a short wrong → right example.
  - Judgment rules go to an occasional review pass by a stronger model.
  - A model readability pass (renaming, folding temporaries, reshaping loops) is
    acceptable whenever the gate re-verifies identical bytes.
- **The checker comes first.** It is run on real generated output, and only the most
  frequent offenders are promoted into the core prompt, so every prompt line is
  justified by data.

---

## Workflow

### Dual workflows, one gate

Two tools produce the same artifact, a headered `wip/` file. Promotion is identical for
both (gate + checker + human), and no source is trusted because a model wrote it.

- **`run.py`**, the model loop. Its role under the new rules is an
  [open question](#open-questions).
- **The manual authoring tool**, e.g. `tools/wip.py edit <addr>`. It:
  - seeds the `wip/` file from the Ghidra draft, with an `origin: manual` line
  - re-gates on every save, with an aligned got/want diff (a local decomp.me loop)
  - runs the rule checker live
  - rewrites the header on request

  It is the convenient path, not a required one: hand edits stay legal because the
  header is hash-bound.

### Contribution flow

- **Unit of change:** one function, or one class's worth, plus the header fields it
  needs.
- **Readability work is wanted.** Renames, placeholder → real types and `func_` →
  symbol in `src/` are legitimate as names arrive.
  - These go in **their own PRs, never mixed into a promotion PR**.
  - Every touched function must re-gate byte-identically.
  - Tree-wide renames use `clang-rename` / `clang-reorder-fields`, not text
    substitution.
- **Formatting:** a committed `.clang-format`, enforced with the auxiliary LLVM, so
  formatting is never a judgment call. Reconstructed SDK and open-source sources are
  exempt (see [`__LINE__`](#__line__)).
- **Claims:** an open **draft PR** touching a function is the claim; there is no
  separate claims protocol.
  - A stale-bot auto-closes inactive drafts, which releases the claim.
  - Revisit if contributors start colliding.
- **Promotion review:** a `wip/` → `src/` PR needs approval from a designated reviewer
  group, enforced by CODEOWNERS and branch protection.
  - Ideally the reviewer is not the author, but this is not strictly required.
  - The repository owner may self-approve.
  - Human review happens before any PR is opened.
- **Commit messages:**
  - no disassembly or byte dumps
  - AI vendor and model disclosed when used
  - promotion commits name the promoted addresses or symbols, so `git log` answers
    "when was X matched"
- **Merge strategy:**
  - **Promotion PRs are squash-merged**: one commit per promotion, authored by the
    contributor, so blame points exactly at the sign-off.
  - **Rename and restructure PRs are merged with history**, so each refactor step
    stays inspectable. Each commit in such a PR must build and re-gate clean on its
    own (bisectable).
- **Tests:** each tool's tests live in `tests/<tool>/` as stdlib `unittest` and run via
  `python3 tools/run_tests.py`.

### CI

There is no hosted CI yet. "CI" in this plan means the local script suite: the gate,
`validate.py`, the rule checker and the tests. Public runners cannot hold the baserom
anyway.

Once a linker works, a public runner could verify without the binary by comparing the
linked build's hash against a committed hash of the original (a hash is not game data).
Before a full link exists, a per-function variant (committed hashes of normalized
reference bodies) could do the same.

---

## Tooling

### Gates

The two matchers live at different layers, and neither replaces the other.

- **bytegate (ours): the inner, pre-link loop.**
  - It compiles one TU, extracts the function by symbol, resolves relocations and
    literal pools from the object, and byte-diffs against the reference slice.
  - It is the per-attempt authority for both manual and loop work, and the
    authoritative gate until the viking fork proves itself.
  - The verdict is pure byte math, independent of any disassembler. It also yields the
    closeness metrics (length delta, diff words).
  - Extent rule: every comparison needs an authoritative instruction-plus-pool extent.
    Missing extents and length mismatches fail closed.
- **viking `check` (our fork): the outer, post-link loop.**
  - It does an instruction-level, symbol-aware comparison over the fully linked build.
    Calls and global-data references resolve symbolically through the `fl` file and the
    decomp symtab, and statuses flip to `Matching`.
  - It takes over the relocation/link check that `linkcheck.py` aimed at, plus
    progress reporting.

### Diffs and progress

- **Human-facing diffs use asm-differ** (it comes via viking).
  - It is capstone-based and decodes the full ARMv8-A FP/NEON set (verified), and it is
    proven on ARM32 in pret projects. It is decomp.me's native diff backend.
  - It diffs by symbol, so the symbol-less nx2elf reference gets names from the fork's
    `fl` file.
- **objdiff is not used as a differ.** Its ARM decoder (unarm 2.3.0) covers only
  ARMv4–v6K + VFPv2, and would mis-decode our ~1,259 ARMv8-A FP/NEON functions. Only
  its Report v2 JSON is used, for decomp.dev. Revisit if unarm gains ARMv8 coverage.
- **Read code with Ghidra, `clang -S`, devkitARM objdump or capstone.** The pinned
  `llvm-objdump` mis-decodes ARM streams.

### Viking fork (AArch32)

The tooling plan depends on an AArch32 port of open-ead/viking (MIT; the active
successor to nx-decomp-tools). Without it, `check` cannot decode our instructions and
the ELF module cannot read our relocations.

- **Viking is AArch64 by assumption, not by design.** The coupling is about 900 lines;
  `fl`, `progress`, `decompme` and the CLI are arch-agnostic.
- **Work:**
  - `cmd_check/function_checker.rs`: replace the ADRP state machine with an ARM32
    literal-pool/GOT tracker.
    - Pool words are compared as data, never disassembled (borrowing the bytegate's
      pool awareness).
    - B/BL and tail-call handling are adapted to ARM32 stubs.
  - `cmd_check/capstone_util.rs`: the arm32 operand model, including shifter operands.
  - `elf/`: `R_ARM_*`, ELF32, PLT = 20-byte header + 12-byte entries, 4-byte GOT
    entries.
  - `asm_differ/env/diff_settings.py`: the arch string.
- **Strategy:**
  - Land an arch-abstraction refactor first, with no behaviour change; this is the
    upstreamable PR.
  - Port behind config (`arch = "arm32"`), keeping every MHGU specific (paths, stub
    shape, function-list format) in our config.
  - Upstream early, to ride viking's churn rather than diverge from it.
- **De-risked:**
  - capstone 5.0.x decodes every ARMv8-A FP class (`vsel*`, `vmaxnm`/`vminnm`,
    `vrintm`/`vrinta`, `vcvtp`), NEON (`vmax`/`vmin`/`vld1`) and every predicated core
    form. This was checked against devkitARM objdump on a 6 MB `.text` slice; only
    undefined and pool-word encodings fail.
  - nx2elf supplies the ELF input.
- **Acceptance:** zero false mismatches on byte-identical pairs across the known-matched
  corpus, and every synthesized corruption caught.

### New tooling

| Tool | Purpose |
| --- | --- |
| `tools/symbols/` | Symbol pipeline (above) |
| Rule checker | Hard-rule gate on the auxiliary LLVM |
| `tools/wip.py` | Manual authoring tool |
| `wip/` header support | Shared by `run.py`, `wip.py`, the validator and the promotion tool |
| Promotion tool | Moves a function into its TU and strips the header |
| Build-time data extraction | Constant tables and assets from the contributor's baserom; a prerequisite for the linked build |
| viking fork | Post-link check, progress, diffs |

### What survives

- The toolchain pin and all compiler-identification evidence
- The architecture facts and the bytegate
- Most of the ledger infrastructure: `ledgerlib`, `validate.py`, `refcache`,
  `revalidate.py`, `importstub.py` and `report.py`
- The test suite
- `run.py`, pending its rewrite

### Retired

| Retired | Why |
| --- | --- |
| All source-shape templates (`templates.py`) | They encoded fixed-offset patterns. Templates may return later under the new rules. |
| Attempt log, `index.json`, stored candidates | Replaced by the canonical `wip/` file. The old backlog is wiped, not archived. |
| `--repair` / `repair.py` | Built around the wiped candidate bank and a purely diff-driven metric that conflicts with the readability gate |
| Benchmark experiments (`benchmark.py`, `experiment.py`, `runs/`) | Guarded flag tuning (closed) and templates (retired). Verdicts are recomputable by re-gating and provenance is in the `wip/` headers, so comparison tooling is a cheap rebuild if ever needed. |
| `--aligned-feedback` and the gate's disasm block | Diffs moved to asm-differ; the gate keeps only byte math |
| Near-miss bank | The canonical `wip/` file replaces it |
| The `"clang"` PATH fallback in `bytegate.py`, `linkcheck.py`, `revalidate.py` and `gen_compile_db.py` | Becomes a hard error (see [Toolchain naming](#toolchain-naming)) |

---

## Environment and pins

The devcontainer and Dockerfile are the source of truth for the environment. Pinned
versions never change without explicit approval.

### Pins (unchanged)

| Component | Pin |
| --- | --- |
| Base image | `ubuntu:24.04` |
| Ghidra | `12.1.2` (not 12.1.4: the prebuilt loader is built against 12.1.2), SHA-256-verified |
| Java | 21 JDK |
| Switch Loader | `1.6.1-c600d05-Ghidra_12.1.2` (full tag), SHA-256-verified |
| clang | `4.0.1`, tarball SHA-256-verified, at `/opt/clang-4.0.1` |
| libtinfo5 | `6.1-1ubuntu1.18.04.1` (the ncurses-5 ABI clang 4.0.1 links against) |

The Ghidra project lives under `baserom/ghidra/`, because it embeds bytes derived from
the binary.

### Additions

| Component | Pin | Purpose |
| --- | --- | --- |
| devkitARM binutils | 2.42 | `arm-none-eabi-objdump`, the reference decoder |
| Python | 3.14, uv-managed | viking. Existing `tools/` stay stdlib-only. |
| Rust toolchain | via a Dockerfile build stage or devcontainer feature | viking fork |
| Auxiliary LLVM 20 | apt `clang-format-20`, `clang-tidy-20`, `clang-tools-20`, `clangd-20` at `1:20.1.2-0ubuntu1~24.04.3` (reproducible via snapshot.ubuntu.com) | Formatting, linting, AST queries, editor support |

- **clang 4.0.1 is used strictly for compiling.** Formatting and AST checks never
  influence codegen, so the version split is safe.
- **Why LLVM 20 rather than the newest release (23.x):** it is exactly pinnable and
  moves only with the base image. Being three majors behind does not matter for
  formatting, AST matching or LSP.
- **If a newer feature is ever needed,** the fallback is the official release tarball,
  SHA-pinned like 4.0.1.
- **clangd 4.0.1 does not exist,** so editor support necessarily comes from LLVM 20.

### Toolchain naming

Every invocation names its version, so nothing can silently pick the wrong compiler.

- The LLVM 20 packages install only versioned names: `clang-20`, `clang++-20`,
  `clangd-20`, …. No unversioned `clang` is installed.
- **`/opt/clang-4.0.1/bin` is off `PATH`.** Only the compiler is exposed, as `clang-4`
  and `clang++-4` symlinks in `/usr/local/bin`.
  - The symlinks point into the untouched, SHA-verified install.
  - The driver picks C or C++ mode from the name prefix and finds its resource dir from
    the real executable path, so the symlinks lose nothing.
  - The bundled 4.0-era `clang-format`/`clang-tidy`/`clang-query` are deliberately not
    exposed.
- Tools take the compiler's absolute path from `config/toolchain.json` and the
  auxiliary tools' names from one config value.
- The devcontainer sets `clangd.path = clangd-20`.

### Submodules

Submodules are commit-pinned and follow the family convention. The placements are
proposed:

| Path | Content |
| --- | --- |
| `tools/nx2elf` | NSO → ELF converter. Contributors build it locally with g++ + make. |
| `lib/nnsdk` | `nn::` declaration headers. NEX also consumes them. |
| `lib/NintendoSDK-NEX` | Added when online code needs it |
| `tools/viking` | Our AArch32 fork, once it exists |

---

## External projects

### Adopted

- **open-ead/viking** (MIT): forked for AArch32 (see [Viking fork](#viking-fork-aarch32)).
  - Its CLI covers `check` (relocation-aware verify), `listsym`, `progress`,
    `decompme` (decomp.me scratch upload), `setup` and `fl` (function lists).
  - It is a Python package with a Rust core.
- **shuffle2/nx2elf**: converts our exact target unmodified into ELF32/EM_ARM/EABI-v5.
  - The output has the correct build ID, a full `.dynsym`, `.rel.dyn`, `.rel.plt`
    (695 `R_ARM_JUMP_SLOT`), and the import stubs rebuilt as a proper `.plt` +
    `.got`/`.got.plt`.
  - Its README's "no 32-bit" known issue is stale.
  - It has **no LICENSE file**, so it is consumed as a submodule and never vendored or
    redistributed. The alternatives are to ask upstream, or to write our own converter.
- **open-ead/nnsdk**: user-created `nn::` headers, 198 across about 35 namespaces,
  broadly overlapping MHGU's 343 `nn::` imports. It is the declaration source for
  compiling game code, and the pairing NEX expects its consumer to provide.
  - Its `lib/nvn` and `lib/gfx` decomps are not needed, because MHGU imports NVN.
  - It has no LICENSE file: consume it and contribute upstream, never copy files in.
  - Its headers target AArch64 games. Prototypes are arch-neutral, but structs with
    pointer or `size_t` members lay out differently under ILP32. Audit per use for
    64-bit assumptions (`static_assert(sizeof…)`, padding arrays, `alignas(8)`).
  - It is written against newer SDKs than 4.4.2, so verify signatures per use against
    our import table; the mangled names are the ground truth.
  - `nnmusl.h` reflects BotW-family musl, not NintendoSDK libc. libc-adjacent
    declarations are ours to write.
- **open-ead/NintendoSDK-NEX**: a decomp of the same library MHGU embeds. It is used as
  a reference and header source; no code is imported.
  - It targets NEX 4.1.2-apprs (SMO 1.0.0), not our 4.4.0, so its objects will not
    byte-match ours.
  - It is early-stage (about 30 `.cpp` files, mostly OnlineCore) and has no LICENSE
    file.
  - **Value:**
    - headers for the NEX API surface Capcom's online code compiles against (verify
      per class)
    - donor intel: The Binding of Isaac: Afterbirth+ ships a debug NEX 4.0.2
      (`docs/paths.txt`, 241 paths), and Minecraft Wii U has NEX 3.9.1/3.10.0 symbols
      without LTO
    - classification anchors
  - Switch NEX is built `-flto`, so MHGU's NEX functions do not map 1:1 to NEX TUs.
  - **pia 5.2.15, MHGU's actual P2P layer, has no known open decomp.**

### References only

- **morerokk/MHGURecomp** (MIT): a static recompilation of MHGU to C, requiring our
  exact build. It is a behavioural reference, not a compiler source.
  - Worth borrowing later:
    - `tools/lifter.py`/`neon.py`, a second AArch32+VFP+NEON semantics implementation
      to cross-check probes
    - `runtime/services/`, for `nn::` semantics
    - `docs/research/` (skill points, small-monster sync), for MHGU struct semantics
    - its licensing pattern, which keeps the MIT code separate from game code
- **Fexty12573/forge**: MHGU data-structure hints. It is a GCC/devkitARM homebrew
  `subsdk`, **not** a compiler option: GCC reproduces 1/40 functions that clang 4.0.1
  matches 40/40.
- **open-ead/nnware**: covers NintendoWare modules MHGU does not use. Its
  AGENTS/CONTRIBUTING is a contribution-framework reference for:
  - no inline asm for matching
  - no `goto` unless plausible
  - no disassembly in code, comments or commits
  - human review before any PR
  - small PRs
  - AI disclosure
- **open-ead/sead, eui, agl, EventFlow, Nitr4m12/xlink2**: absent from MHGU, so there
  is no code to import. sead remains a conventions reference (`MATCHING_HACK_NX_CLANG`).

### Not adopted

- **open-ead/botw-lib-musl**: an AArch64-only binary build of musl. MHGU's libc is
  NintendoSDK's, substituting musl would guarantee mismatches, and there is no
  libc-linking need today.
- **nx-decomp-tools** and its binaries: superseded by viking.
- **reccmp**: MSVC/x86 only.

### Reference list for AGENTS.md

- **Dependencies:** viking (our fork), nx2elf, nnsdk, NintendoSDK-NEX
- **Name and data sources:** MHGURecomp, forge
- **Inspirations and references:**
  - lemiur/Game-Decompilation-Skill-For-Claude (`decomp-code-rules`)
  - OdysseyDecomp
  - open-ead/sead
  - Lego City Undercover decomp
  - nnware
  - pret / zeldaret
  - sm64ds-decomp
  - sotn-decomp
  - ssbu-decomp
  - decomp.me

---

## Repository hygiene

- **Never commit** game data or anything derived from the binary. This covers
  decompiler and disassembler output, Ghidra drafts and memory dumps, and extends to
  issue/PR attachments and logs.
  - Contributors supply their own copy under `baserom/`, which is git-ignored wholesale.
- **Snippets in docs:** short illustrative instruction snippets are allowed, but never
  tied to real function names. One line next to the no-proprietary-code rule covers
  this.
- **Data:** original data and assets are never tracked. The constant tables and assets
  a TU needs are extracted from the contributor's baserom at build time.
- The rules stay short. There is no allowed/forbidden list and no extra license stance.

---

## Documentation

- **AGENTS.md is rewritten** from this plan.
  - The "What this project is" section gains one framing sentence: readability-first,
    built for outside contribution.
  - A **hard-rules block** opens the document: no fixed offsets, the inline-assembly
    rule, never commit game data.
  - The principles follow [Principles](#principles); the old "byte-match first,
    readability second" principle is deleted.
  - Compiler evidence stays in `docs/` and is not duplicated in AGENTS.md.
- **README.md is human-only,** except for a reserved end-of-file section, **"Agent notes
  for review"**.
  - Agents add short bullet entries there.
  - A human promotes an entry into the main body and deletes it.
  - This replaces the old `>🤖`/`🤖<` inline markers.
- **CONTRIBUTING.md** (new) holds the contribution mechanics: the license, the PR flow,
  claims, review and commit messages. AGENTS.md points to it.
- **`docs/` is consolidated** alongside the AGENTS.md rewrite.

---

## Restart steps

- [ ] Clear and rebuild the ledger (`config/main/ledger.tsv` and generated state).
- [ ] Delete all current `src/**/*.cpp` and the old attempt backlog.
- [ ] Revise `tools/`: keep the survivors, remove the retired subsystems, and add the
      new tooling.
- [ ] Update the devcontainer: LLVM 20, the `clang-4` symlinks, the PATH change, the
      added pins and the submodules.
- [ ] Prerequisite work (symbols and data model), in parallel with the viking fork.
- [ ] Redo the decompilation from scratch under the new rules.

---

## Open questions

1. **Ledger schema.** Which columns are needed now that state is matched/unmatched,
   classification is a separate axis, and code lives in TUs?
2. **Model-loop role.** What does `run.py` become under the new rules: its prompts, its
   queue, and its interaction with the checker?
3. **Adopted rule set.** Which of lemiur's `[match]` rules apply, adapted to clang
   4.0.1/C++17, with one matcher per rule?
4. **Stale-draft window.** How long before an inactive draft PR is auto-closed?
5. **Templates.** Is any template mechanism worth rebuilding under the new rules?
