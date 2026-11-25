# MHGU Decomp — Revamp Plan

**Status: DRAFT (living document).** Working plan for restarting the project on
readability-first principles. Decisions are recorded here as they're made; once the
review is complete this becomes the roadmap for the rebuild, and the durable parts
move into a rewritten `AGENTS.md`.

Inspiration: [An open letter to matching decompilation devs](https://old.reddit.com/r/decomps/comments/1y2wca7/an_open_letter_to_matching_decompilation_devs/) (r/decomps).

---

## Why restart

The first pass optimized for agent cost per byte-match. That produced:

- **Fakematches** — fixed-offset bodies (`*(float *)((char *)v + 0x5c)`) that byte-match
  but can't be what the original source looked like. The loop's own templates
  (`masked-pointer-add`, `masked-pointer-float`) *teach* this pattern.
- **Readability deferred indefinitely** — "byte-match first, readability at ~90%" meant
  never, in practice.
- **No type/symbol groundwork** — decompiling function-by-function with no data model,
  so every access is an anonymous offset.
- **No contribution surface** — tooling and ledger built for a solo automated workflow.

## The letter's four basics

1. **Typed members, never fixed offsets.** A function that uses fixed offsets is *not
   matched*, even if the bytes agree. A type is declared once, and only once. Fixed
   offsets are the leading cause of fakematches and actively slow matching down (good
   typing → pattern recognition → faster work).
2. **Open source today.** Public repo, permissive license (letter suggests CC0). Eyes
   on the code early catch fakematches before they fossilize; games share code, so a
   clean decomp of one title advances others.
3. **Use debug symbols when you can get them.** Check debugging.games for related
   games. Even partial, inaccurate-ish naming helps matching and readability a lot.
4. **Readability can't be a later thing.** Readability *is* the point of matching
   decomp — the binary is already perfectly adequate unreadable code. Hard rules about
   readability and bad matches from day one save tokens and rework later.

## The four pillars of the revamp

> Guiding inversion: **readability comes first; byte matching is the validation** —
> not the other way around.

1. **Byte-matched code** — unchanged standard; the binary remains the final arbiter.
2. **Readability as a gate criterion** — a match that violates the typing/readability
   rules is not a match. Definition of "done" gains non-byte criteria.
3. **Symbols & data model before decomp** — evaluate the MHXX (JP version of MHGU)
   file from debugging.games and any other dumps *before* writing C++; derive types
   first, decompile against them.
4. **Contribution framework early** — licensing, docs, and workflow designed for
   outside contributors from the start, not retrofitted.

## Scope: game code only (decided 2026-11-24)

**We byte-match and decompile strictly game code.** NintendoSDK/library code embedded
in the statically-linked binary is out of scope for decompilation — it gets
classified, excluded from the progress denominator, and satisfied later from outside
sources.

The binary's library inventory (from version-tag strings in `.rodata`):

| Component | Version | Evidence | Endgame source |
| --- | --- | --- | --- |
| NintendoSDK-NEX | 4.4.0 AGQ (2018-01-17) | `SDK MW+Nintendo+NEX-4_4_0-AGQ`, `ead-p2p` build path | open-ead/NintendoSDK-NEX |
| pia (P2P networking) | 5.2.15 | `SDK MW+Nintendo+Pia{Common,Inet,Local,Transport}-5_2_15` | none known yet |
| libcurl (SDK port) | SDK 4.4.2 | `SDK MW+Nintendo+NintendoSDK_libcurl-4_4_2-Release` | upstream curl, version-identified |
| libc++ / libc | clang-4.0.1-era / SDK | (unlabeled, statically linked) | upstream libc++ (OSS); SDK libc via community |

**The `nn::` service APIs are not in `main.nso` at all** (found 2026-11-24 via the
import table): the 515 unique imports (343 `nn::` — fs, hid, audio, account, socket,
nifm, ldn, friends, web, swkbd, bcat, pctl, ec, aoc, oe, vi, time, codec, crypto,
os, …; plus `movie::` (multimedia), `nv::` (NVN), `__aeabi_*` and parts of
libc/libc++) are resolved from **subsdk NSOs** in the Program NCA at load time. The
674 veneer stubs are exactly this boundary. Consequences: (1) MHGU's subsdk NSOs
(their implementations) are out of scope by construction — we'd have to extract and
target separate binaries to even see that code; (2) the in-`main` SDK surface is
only NEX + pia + curl + statically-linked libc/libc++ support code; (3) the veneer
stubs double as a *named* API boundary — the import table gives real `nn::` names
for free.

- **"Game code"** = Capcom's code: MHGU game logic + their framework. This is also
  the code shared with MHXX/3DS and other Capcom titles — the part with community
  value (the letter's point 2).
- **Correction to "fill in later with similar libraries":** a *similar* library can
  never byte-match (botw-lib-musl proved that: wrong bytes by construction). The
  fill-in order is: (1) **upstream source** for open components (curl, libc++) —
  version-identify, compile with the pin, byte-verify, no decompilation;
  (2) **community matching decomps** for Nintendo code (NEX, nn::); (3) only if a
  full-binary link ever becomes a goal and nobody has matched them, decompile the
  remainder ourselves — or link objects extracted from the contributor's own
  baserom at build time (never committed, same rule as `baserom/`).
- **Consequences:** the ledger needs a classification axis (game / sdk / oss /
  unknown) — feeds the progress denominator (game code only) and the model-loop
  queue; static-link boundary work becomes part of Phase 0 (SDK path strings,
  version tags, assert strings, and imported symbol names are the classifiers).
  The near-term "done" is per-function byte match on game code, not a full-binary
  link.
- **Confirmed absent** (0 hits in imports and `.rodata`): sead, agl, eui, xlink2,
  EventFlow — Nintendo EAD first-party libraries; and `nn::atk`/`font`/`g3d`/
  `ui2d`/`vfx` (the NintendoWare modules nnware covers). Capcom's engine replaces
  them all.

## Phase 0 — symbol & data-model groundwork (before any decomp)

**Goal:** start decompiling with real names, types, and module structure already in
place — never write a function against an anonymous offset.

### Donor inventory (everything under git-ignored `baserom/`)

| Build | File → extraction | `.text` size | Symbols | Role |
| --- | --- | --- | --- | --- |
| **MHXX 1.0 JP** (2017-08) | `work/main` → `work/nso_mhxx/` | 0x13a34a0 | **14,635 reflection strings** | **Name donor** — the only reflection-rich Switch build in the family |
| **MHXX final update JP** | `main.jp.nso` → `work/nso_mhxx_final/` | 0x13e6618 (~54 KB from MHGU) | 586 (stripped) | **Byte donor** — same SDK build as MHGU (4.4.1 v67371264) |
| **MHGU v0 + update** (target) | `main.v0.nso` / `main.nso` → `work/nso_base/` + `work/nso_update/` | 0x13f1dec | 586 / 587 (stripped) | Target |
| **MHX 3DS JP** | `work/3ds-mhx-debug/` (ExeFS + RomFS) | ARMv6 — n/a | **3,915 CRO symbols** + ~4,011 typeinfo names | **Semantic dictionary** |

Key facts behind the roles:

- **The DTI-name strip tracks build era, not region.** Everything built after ~2017
  (MHGU from day one, late JP updates) shipped stripped; 1.0 JP is the sole survivor.
- 1.0's strings come from MT Framework `DTI` statics + `nn::pia`/`nvn` RTTI. The
  namespaces are the game's module map: `nn::` 1356, `nEnemy::` 246, `nvn::` 172,
  `sSound::` 155, `sCollision::` 127, `sEffect::` 69 … with a consistent
  `n*`/`s*`/`u*`/`c*`/`a*`/`r*` prefix convention.
- 3DS CROs carry **true linker symbol tables** (name→address): 96 modules — 49
  `roEm*` (enemy AI), 26 `roEms*`, 16 `roPlayerQuest*`, plus
  village/title/result/quest/swkbd. Full class APIs incl. enum taxonomy (`nShell::`,
  `nHit::`, `MOT_TYPE`); field asserts (`em->mEmScale`, `fw->mKabeHeight`,
  `fw->mNoNikuTimer`); CRO0 magic at file offset 0x80. The CRR is nameless —
  main-binary names come from the CRO import tables.
- 28 `mParam.*`/`cmnData.*` struct-field strings exist in **all** Switch builds —
  directly usable MHGU field names (romanized JP: `hokaku`=capture, …).
- 3DS naming matches the 1.0 strings (`uBaseModel`, `uFestaChar`, `nEnemy`) →
  lineage confirmed, join keys exist.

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

Multi-oracle: matching is per-function, so every donor pair only adds coverage —
direct 1.0→MHGU matching stays as fallback wherever the bridge drops.

### Pipeline (new tooling, `tools/symbols/`)

- [x] Identify + acquire donors
- [ ] Parse CRO/CRR symbol tables (3DS) → semantic name DB (class → methods,
      signatures, fields, enums, hierarchy)
- [ ] Ghidra headless on 1.0: xref name string → DTI struct → vtable/methods →
      `name → address` map
- [ ] Join 3DS semantic DB ↔ 1.0 map on class+signature
- [ ] Normalized byte-signature matcher (mask immediates/pool words) for the
      1.0→final→MHGU hops; report per-hop function match rates
- [ ] Import matched names + class structure into the MHGU Ghidra project
- [ ] Emit first type headers (`include/`) from the DTI class map
- [ ] (later, if obtainable) MHXX 3DS — expansion-monster CRO symbols; not on
      debugging.games, WANTED/CONTRIBUTING there are options

## Restart mechanics (agreed)

- [ ] Clear and rebuild the ledger (`config/main/ledger.tsv` + generated state).
- [ ] Delete all current `src/**/*.cpp` (and any banked candidates that violate the new rules).
- [ ] Revise tooling — most of `tools/` survives (gate, ledger infra, loop, tests);
      prompts/templates that encode fixed-offset patterns do not.
- [ ] Redo the decompilation from scratch under the new rules.

## External corroboration: MHGURecomp (checked 2026-11-24)

[morerokk/MHGURecomp](https://github.com/morerokk/MHGURecomp) — a static recompilation
of MHGU to C (MIT; cloned to `baserom/work/ref/MHGURecomp/` for reference). Verified
against our binaries:

- **Their required build is our exact target.** They pin `main` build ID
  `FB08F1D20FD1204F…` = our `baserom/main.nso` module_id — their entire analysis
  applies to our binary.
- **SDK version correction:** build-path strings in all late builds read
  `D:/NX_SDK/NintendoSDK-4_4_2/...` — the SDK is **4.4.2** (our docs said "4.4.x";
  the `4.4.1` figure is the *SdkAddon* component, a different field). Config string
  `NX-NXFP2-a32` present in all four builds.
- **MHXX 1.0 was built with NintendoSDK 1.4.2** (`D:/NX_SDK/NintendoSDK-1_4_2/…`) —
  much older than MHGU's 4.4.2. Consequence: the 1.0→final hop crosses an SDK
  upgrade, so SDK-inline-heavy code differs there even where game code doesn't;
  prefer game-code anchors when porting names across that hop. (final→MHGU crosses
  no SDK change.)
- **ARM mode only** (no Thumb) — confirmed independently.
- **`.ARM.exidx` covers every function** (their `tools/gen.py` uses it for function
  discovery) — an independent function-boundary oracle for the ledger, and proof the
  game was built *with* unwind tables (so no `-fno-unwind-tables` in the pin, which
  matches).
- Not a compiler-identification source: they lift to C for *behavioral* equivalence
  on x86-64 and never needed the original compiler. Our clang-fork question remains
  ours alone.
- Worth borrowing later: `tools/lifter.py`/`neon.py` (second implementation of
  AArch32+VFP+NEON semantics to cross-check our probes), `runtime/services/` (nn::
  semantics), `docs/research/` (skill-points, small-monster-sync — MHGU struct
  semantics), and their MIT/game-code-separated licensing pattern.

## Community tooling evaluations (AGENTS review item 5)

Evaluating open-ead/community tools for adoption (clones under `baserom/work/ref/`).
Reports so far:

- **nx-decomp-tools → viking** (both MIT). The old repo is inactive; **viking** is the
  official rewrite (v0.1.7, Nov 2026, very active): Python ≥3.14 package + Rust core,
  CLI with `check` (relocation-aware bytecode verify), `listsym`, `progress`,
  `decompme` (decomp.me scratch upload — matches our review-UI goal), `setup`, `fl`
  (function lists). Still **AArch64-only by assumption, not by design**: the coupling
  is ~900 lines — `function_checker.rs` (420, ADRP-state machine + arm64 capstone),
  `capstone_util.rs` (93), `elf/` (~560, `R_AARCH64_*`, PLT stride 0x10, GOT entry 8),
  `diff_settings.py` (arch string). `fl`/`progress`/`decompme`/CLI are arch-agnostic.
- **Fork sizing (AArch32 port)**: feasible and small. Real work = replacing the
  ADRP state machine with an ARM32 literal-pool/GOT tracker (our bytegate + Ghidra
  loader already understand these idioms); ARM-mode-only target (no Thumb) halves the
  problem. **Both risks resolved (2026-11-24):** (1) *capstone arm32 decode* — verified
  against devkitARM objdump ground truth on a 6 MB `.text` slice: all ARMv8-A FP classes
  (`vsel*`/`vmaxnm`/`vminnm`/`vrintm`/`vrinta`/`vcvtp`), NEON (`vmax`/`vmin`/`vld1`) and
  every predicated core form (`ldrbne`, `bxne`, `popne {…,pc}`, …) decode correctly
  (capstone 5.0.x). Only undefined/pool-word encodings fail — the checker must treat
  literal-pool words as data regardless, and our bytegate already has that pool
  awareness to borrow. (2) *NSO→ELF input path* — solved by nx2elf (below).
  Strategy: fork, land an arch-abstraction refactor first (upstreamable), port behind
  config, keep MHGU facts in config; validate against our ~2,300 known-matched corpus
  (an oracle most ports lack). Our bytegate stays authoritative until the fork proves
  itself. Environment costs agreed as non-blockers: Python 3.14 via uv, Rust via
  Dockerfile build stage / devcontainer feature.
- **shuffle2/nx2elf** (no license — see caveat): **verified working on our exact
  target**. Built unmodified, converted `baserom/main.nso` → ELF32/EM_ARM/EABI-v5
  with correct build ID, full `.dynsym`, `.rel.dyn` (171k `R_ARM_RELATIVE`, 1.3k
  `R_ARM_ABS32`, 11 `R_ARM_GLOB_DAT`), `.rel.plt` (695 `R_ARM_JUMP_SLOT`), and the
  `.text`-end import stubs reconstructed as a proper `.plt` (20-byte header + 695 ×
  12-byte entries) + `.got`/`.got.plt`. README's "no 32-bit" known-issue is stale
  (PR #21, 2026-04). This is exactly the ELF shape viking consumes → the fork's input
  path is solved. Caveats: **no LICENSE file** (use locally; do not vendor/redistribute;
  options: ask upstream, or write our own converter later — we know the format);
  rebases to 0 (ledger addresses map by −0x60000000); `.ARM.exidx` not carried into
  the ELF (our tools read it from the NSO directly). Output: `baserom/work/nx2elf/main.elf`
  (git-ignored). **Consumption (decided 2026-11-24): git submodule**, matching what
  other projects in the family do — not vendored into our repo, not baked into the
  container image; contributors build it from the submodule locally (g++ + make, no
  deps). Referencing upstream instead of redistributing also sidesteps the
  missing-license problem.

- **open-ead/botw-lib-musl**: a **binary-only** build of musl libc 1.2.2 (MIT) —
  headers + `libc.so` + stub `.a`s + CRT objects + `musl-clang` wrapper scripts —
  that the BotW decomp links its *rebuilt* executable against, because Nintendo's
  SDK libc is proprietary and a runnable rebuild still needs *some* libc.
  **Decision: don't adopt.** (1) The build is **AArch64 ELF64 only** — useless for
  our AArch32 target, headers included (`bits/alltypes.h` is arch-generated).
  (2) The premise doesn't transfer: MHGU's libc is NintendoSDK's — under the new
  scope we don't byte-match SDK code, and if we ever did, substituting musl would
  guarantee mismatches; the repo has no build scripts to retarget anyway. (3) We have no linking-against-libc need today (per-function
  gate; the vendor link is already known-unreproducible by GNU ld/lld). If a
  runnable rebuild ever becomes a goal, building musl for ARM32 from source
  ourselves is trivial compared to everything else that goal implies.

- **open-ead/sead, eui, agl, EventFlow, Nitr4m12/xlink2**: **not applicable** —
  Nintendo EAD first-party libraries, confirmed absent from MHGU's binary (0 string
  hits; see *Scope: game code only*). No code overlap → nothing to import. Residual
  value as *conventions* references only (sead: matching-C++ style and the
  `MATCHING_HACK_NX_CLANG` precedent; the family layout for submodule-organized
  library projects).

- **open-ead/NintendoSDK-NEX**: open-ead's decomp of NEX (Quazal Rendez-Vous
  derivative) — the same library MHGU embeds (4.4.0 AGQ). **Decision: adopt as
  reference; don't import code.** Facts: targets **NEX 4.1.2-apprs** (SMO 1.0.0)
  only — version mismatch with our 4.4.0, so their objects won't byte-match our NEX
  code; early-stage (~30 `.cpp`, mostly OnlineCore platform core); **no LICENSE
  file** (unlike most open-ead repos — treat as reference-only, contribute upstream
  rather than copying). Value under the game-code-only scope: (1) **headers** for
  the NEX API surface — class layouts/declarations to compile Capcom's online code
  against (4.1.x↔4.4.0 same major; verify per-class when used); (2) **donor intel**
  — The Binding of Isaac: Afterbirth+ ships a *debug* NEX 4.0.2 (asserts in nearly
  every function; `docs/paths.txt` = 241 file paths), Minecraft Wii U has NEX
  3.9.1/3.10.0 symbols without LTO — the same donor pattern as our MHXX 1.0;
  (3) **classification anchors** — MHGU's `.rodata` holds **76 OnlineCore/RendezVous
  assert strings** (same paths as their list) → identifies NEX regions for the
  ledger's sdk class; (4) **LTO warning** — Switch NEX is built `-flto`
  (cross-module inlining), so NEX functions in MHGU don't map 1:1 to NEX TUs;
  expect "merged" code when we get there. **Consumed as a pair with nnsdk** — NEX
  deliberately doesn't submodule nnsdk (circular-dependency avoidance); the
  consuming project is expected to provide it. **Gap noted:** pia
  5.2.15 (MHGU's actual P2P layer) has no known open decomp — this project covers
  NEX only.

- **open-ead/nnware**: decomp of NintendoWare modules (`nn::atk`, `nn::font`,
  `nn::g3d`, `nn::ui2d`, `nn::vfx` — headers mostly from OdysseyReversed; 5 `.cpp`,
  40 headers, no LICENSE file). **Decision: not applicable** — MHGU uses none of
  these modules (0 hits in the import table and `.rodata`; Capcom's engine replaces
  them). Skipped (2026-11-24). Residual value: its **AGENTS.md/CONTRIBUTING.md is a
  contribution-framework reference** for pillar 4 — notable rules: no inline asm for
  matching (prefer an honest non-match for register-allocation-only diffs), no
  `goto` unless plausible in the original, no disassembly in code/comments/commits,
  human review before any PR, small focused PRs, disclose AI vendor/model in
  commit messages.

- **open-ead/nnsdk**: user-created `nn::` SDK headers for matching decomps (RE'd
  from public sources; 198 headers across ~35 namespaces — fs, hid, audio, account,
  socket, nifm, friends, swkbd, bcat, oe, vi, time, crypto, os, err, … — broad
  overlap with MHGU's 343 `nn::` imports) plus decomps of statically-linked SDK
  modules (`lib/nvn`, `lib/gfx`, 32 `.cpp` — not needed: MHGU *imports* NVN rather
  than embedding it). Very active (commits this week). **Decision: adopt as a git
  submodule** — this is the `nn::` declaration source for compiling game code, and
  the pairing NEX expects the consuming project to provide. Caveats: (1) **no
  LICENSE file** (same posture as NEX: consume and contribute upstream, don't copy
  files in); (2) **headers target AArch64 games** — declarations/prototypes are
  arch-neutral, but structs with pointer/`size_t` members lay out differently under
  our ILP32 target; audit for 64-bit assumptions (`static_assert(sizeof…)`, padding
  arrays, `alignas(8)`) per-use — the compiler reproduces ARM32 layouts correctly
  *if* the definitions are faithful; (3) **SDK-version drift** — written against
  newer SDKs than our 4.4.2; verify signatures per-use against our exact import
  table (the mangled names are ground truth); (4) `nnmusl.h` reflects the
  BotW-family musl setup, not NintendoSDK libc — libc-adjacent declarations are
  ours to write.

All queue items evaluated (2026-11-24). Adopted: **viking** (fork for AArch32),
**nx2elf** (submodule), **NintendoSDK-NEX** (reference, +nnsdk pair),
**nnsdk** (submodule). Skipped: nx-decomp-tools-binaries, botw-lib-musl,
sead/eui/agl/EventFlow/xlink2, nnware.

## Viking fork: AArch32 port (required workstream)

The central-tooling bet **requires** an AArch32-compatible patch/fork of viking:
without it `check` cannot decode our instructions and the ELF module cannot read our
relocations. This runs **in parallel with Phase 0** (symbol & data model) — not
before, not after.

Scope (from the sizing above, ~900 coupled lines):

- `cmd_check/function_checker.rs` — replace the ADRP state machine with an ARM32
  literal-pool/GOT tracker; literal-pool words treated as data (byte-compared, not
  disassembled — pool awareness borrowed from our bytegate); B/BL + tail-call
  handling adapted to ARM32 veneers.
- `cmd_check/capstone_util.rs` — arm32 operand model (incl. shifter operands).
- `elf/` — `R_ARM_*` constants, PLT = 20-byte header + 12-byte entries, GOT entry
  4 bytes, ELF32.
- `asm_differ/env/diff_settings.py` — arch string.
- Arch abstraction lands **first** as a no-behavior-change refactor (the
  upstreamable PR); the port sits behind config (`arch = "arm32"`); every MHGU
  specific (paths, veneer shape, function-list format) stays in our config files.

De-risked already (see evaluations above): nx2elf input path verified on the real
target; capstone arm32 decodes our full instruction set (ARMv8-A FP, NEON,
predication).

Gate discipline: our bytegate stays the authoritative gate until the fork's `check`
validates against the matched corpus (zero false mismatches on byte-identical pairs;
synthesized corruptions all caught). Upstream early so we ride viking's churn instead
of diverging from it.

**Two-gate layering (decided 2026-11-24):** the matchers live at different layers;
neither replaces the other.

- **bytegate (ours) — inner loop, pre-link.** Compiles a single TU, extracts the
  function, resolves relocations/pools from the object, byte-diffs against the
  reference slice. The per-attempt authority for manual and loop work; produces the
  closeness metrics (length delta, diff words) that `wip/` tracking needs (recomputed on
  demand, never stored in the tree); the verdict is pure byte math, independent of any disassembler.
- **viking `check` (forked) — outer loop, post-link.** Instruction-level, symbol-aware
  comparison over the fully linked build: calls and global-data references are
  resolved symbolically (`fl` file + decomp symtab), statuses flip to `Matching`,
  asm-differ renders the visual diff. Absorbs the old Phase-3 relocation/link-check
  aspiration (`linkcheck.py`) and progress reporting.

## What survives untouched

- Toolchain pin (clang 4.0.1 + `-pre-RA-sched=source`) and all compiler-identification
  evidence — settled, expensive to rederive.
- Architecture facts (AArch32, memory map, NSO layout).
- Compiler-behavior knowledge (if-conversion residuals, writeback semantics, veneers)
  — as *diagnostics*, not as fixed-offset prescriptions.
- Most of `tools/` and the test suite.
- Repo hygiene rules (no game data committed, ever).

## Open decisions

| # | Question | Options | Status |
| --- | --- | --- | --- |
| 1 | License | Keep GPL-3.0 / switch to CC0 (letter's recommendation; standard for matching decomps, maximizes cross-project reuse; trivial to change now, hard once contributors join) | **Decided (2026-11-24): keep GPL-3.0.** Copyleft chosen deliberately; contribution docs should state it plainly so inbound licensing is never ambiguous |
| 2 | MHXX symbol file | What format is the debugging.games dump? How to map JP-build symbols onto the MHGU update build (byte-signature matching, BinDiff/Diaphora-style)? | **Resolved (2026-11-24):** the file is not a symbol map — it's the **MHXX (JP) `main` NSO itself**, a full donor binary. Its `.rodata` carries **14,635 unique mangled C++ symbol strings** (vs 587 in MHGU): MT Framework DTI reflection names + NintendoSDK RTTI names — real classes (`cGUIObject`, `cItemPouch`, `nEnemy`, `sSound`…), methods with signatures, statics/constants, and the game's module prefixes (`n*`/`s*`/`u*`/`c*`/`a*`/`r*`). Port path: string→DTI-struct→vtable/method xref in Ghidra → name→address map → normalized byte-signature match onto MHGU. Extracted at `baserom/work/nso_mhxx/` (never committed) |
| 3 | New "definition of done" | Byte match + typed members + naming + relocation check; what exactly is the readability bar, and who/what enforces it? | **Decided (2026-11-25):** done = promoted to `src/`; see the review-log row "Validation / definition of done" |
| 4 | Fixed-offset escape hatch | Are there *any* legitimate fixed-offset cases (e.g. genuinely untyped scratch access)? Letter says hard rule; exact wording TBD | **Decided: zero tolerance.** No offsets into game structures in `src/`; unknown regions are declared padding in a single header (partial-struct idiom, `static_assert` on offsetof/sizeof); exploration happens in Ghidra/notes, never in the tree; functions become eligible only when their types exist. Candidate-tier human review absorbs "was the original idiom genuinely `char*`?" edge cases |
| 5 | Ledger schema | Rebuild from scratch — keep the partition model? Add per-entry typing/readability state? | open |
| 6 | Model-loop role | Keep the LLM loop under the new rules (rewritten prompts, no offset templates)? What changes in the gate? | open |
| 7 | lemiur's Game-Decompilation-Skill-For-Claude | Review later for anything worth borrowing (user's workflow is script-driven) | **Reviewed (2026-11-25):** the Claude-skill workflow is not adopted; the `decomp-code-rules` content is: the tier idea (only mechanically checkable rules may gate), the two laws (the bytes win; identical bytes alone are not a match), the fakematch catalogue, two-number progress reporting. Adapted rule set still to be chosen (see "Validation / definition of done"). CC BY 4.0 — attribute any text we adapt |
| 8 | Generated-vs-reviewed tiers | Letter implies unreadable output shouldn't count as matched at all — collapse the tier system? | **Decided (2026-11-24):** collapsed — see review-log row "Generated vs. reviewed code". No third tier in the ledger; candidates exist only in auxiliary tracking, never as `matched` |

## AGENTS.md section review log

Reviewing section by section; dispositions recorded here as decided.

| AGENTS.md section | Proposed disposition | Decision |
| --- | --- | --- |
| What this project is | Keep, add readability/contribution framing | **Decided (2026-11-24):** keep the section's shape; add one framing sentence (readability-first, built for outside contribution from day one). Contribution *mechanics* live outside it — planned `CONTRIBUTING.md`; AGENTS.md may gain a pointer note once the mechanics are defined |
| Core principles | **Rewrite** — add "typed members, never fixed offsets", "readability is a gate criterion"; delete "byte-match first, readability second" | **Agreed** — rewrite with the readability-first framing ("readability comes first; byte matching is the validation") + no-fixed-offsets rule; old principle 5 deleted |
| README is human-facing | Keep the convention, replace the mechanism | **Decided (2026-11-24):** drop the inline `>🤖`/`🤖<` markers. The README gains a reserved end-of-file section titled **"Agent notes for review"** — the *only* part agents may edit. Agents add entries there as bullet points / short summaries; a human promotes them into the main body and deletes the entry. Everything else in the README is human-only |
| Generated vs. reviewed code | Collapse to two ledger states + review gate | **Decided (2026-11-24):** ledger status is just **matched / unmatched** (kinds like import-stub stay a separate axis, not states). `matched` requires the byte gate + human review; approval attribution is the git commit that introduces the file into `src/` (blame) — no in-file marker. `src/` = matched only. **`wip/`** (committed) holds everything in progress: byte-passing-but-unreviewed code *and* readable near-misses. No index ledger — the directory itself is the queue and everything committed there is up for grabs. Review tooling (decomp.me-style bytegate/asm-diff compare, possibly decomp.me integration) deferred to the tooling phase |
| Environment & pins | Keep unchanged | **Decided (2026-11-24):** keep the pins, modernize the tooling story. **Keep:** Ghidra 12.1.2 + SHA, Java 21, Switch Loader 1.6.1 full tag + SHA, clang 4.0.1 + tarball SHA, libtinfo5, `ubuntu:24.04` base, the Ghidra-project-location rules, and the never-change-without-approval stance. **Add to the pins table:** devkitARM binutils (`arm-none-eabi-objdump` is already our load-bearing reference decoder); Python 3.14 (uv-managed — container bump rides the viking workstream; existing `tools/` are stdlib-only and unaffected) and a Rust toolchain (Dockerfile build stage or devcontainer feature) for the viking fork. **Remove:** nothing from the table; nstool/hactool stay unmentioned (dump-acquisition workflows are not documented). **New "Submodules" block** (family convention, placements proposed): `tools/nx2elf` (contributors build locally, g++ + make), `lib/nnsdk` (the `nn::` header source, also consumed by NEX), `lib/NintendoSDK-NEX` later when online code needs it, `tools/viking` (our AArch32 fork, once it exists). Submodules are commit-pinned like everything else. **Auxiliary LLVM toolchain (added 2026-11-25):** clang 4.0.1 is used **strictly for compiling**; formatting, linting, AST queries and editor support come from **LLVM 20 via the Ubuntu 24.04 archive** — apt packages `clang-format-20`, `clang-tidy-20`, `clang-tools-20` (`clang-query`, `clang-apply-replacements`, …), `clangd-20`, pinned to the exact package version (`1:20.1.2-0ubuntu1~24.04.3` at time of writing; reproducible via snapshot.ubuntu.com) and added to the pins table. Chosen over the newest release (23.x) because it is exactly pinnable and moves only with the base image; three majors behind is irrelevant for formatting/AST matching/LSP. The packages pull in `clang-20` as a dependency, but only under versioned names (`/usr/bin/clang-20`) — no unversioned `clang` is installed. Tools invoke them by versioned name through one config value (as `config/toolchain.json` does for the compiler). Fallback if a 21+ feature is ever needed: official release tarball, SHA-pinned, same pattern as 4.0.1. **Versioned naming for the pin too:** `/opt/clang-4.0.1/bin` is **removed from `PATH`**; only the compiler is exposed, as `clang-4` / `clang++-4` symlinks in `/usr/local/bin` pointing into the untouched, SHA-verified `/opt/clang-4.0.1/bin` (major-only, matching the modern `clang-20` / `clang++-20` convention; the driver selects C/C++ mode from the name prefix and finds its resource dir from the real executable path, so symlinked names lose nothing). Its bundled 4.0-era `clang-format`/`clang-tidy`/`clang-query` are deliberately not exposed. Result: no unversioned `clang` anywhere in the image, so every invocation names its version and nothing can silently pick the wrong one. Tooling already uses the absolute path from `config/toolchain.json`; its `"clang"` fallback in `bytegate.py`/`linkcheck.py`/`revalidate.py`/`gen_compile_db.py` should become a hard error. The devcontainer's clangd extension gets `clangd.path = clangd-20`. Formatting and AST checks never influence codegen, so the version split is safe |
| Architecture (confirmed) | Keep unchanged | **Decided (2026-11-24):** keep as verified fact (AArch32, base `0x60000000`, memory map, update-as-target, the relocation-metadata paragraph) — re-verified against the nx2elf ELF. Three additions: (1) **subsdk import boundary** — 515 unique imported symbols (343 `nn::`, plus `movie::`, `nv::`/NVN, `nnssl*`, libc/libm incl. `__nnmusl_*`, `__aeabi_*`) resolve from subsdk NSOs; the `nn::` service implementations are not in `main.nso`, and the veneer stubs are exactly this boundary (see Scope); (2) **`.ARM.exidx` function-boundary oracle** — every compiled function has an 8-byte PREL31 unwind entry (located via the module's dynamic section); MHGURecomp's `tools/gen.py` discovers functions from exactly this — use it to seed/validate the ledger partition instead of Ghidra body spans alone; (3) **nx2elf address mapping** — ELF vaddr = ledger address − `0x60000000`; the text segment's first `0x288` bytes become `.init` (`.text` proper starts at vaddr `0x288`; `.plt` `0x13efd44`, `.got` `0x1838af0`, `.init_array` `0x1848900` all match). **Veneer stubs fully identified (2026-11-24):** `.plt` = 20-byte PLT0 header + 695 stubs, all in the standard 3-instruction shape, and 695/695 join slot→`.rel.plt` to a symbol name — the old byte detector (674 anonymous stubs) is superseded; rebuild `import-stub` rows from relocations (complete, real names), and `importstub.py`'s byte re-derivation still applies on that input |
| Compiler & runtime (pin, residuals, config search) | Keep as evidence; reframe "source shapes" — delete offset-teaching templates, keep compiler-behavior facts | **Agreed** — scrap ALL current templates; rework templates later under the new rules. When rewriting: correct the SDK version to NintendoSDK **4.4.2** (build-path strings; the 4.4.1 figure is the SdkAddon component) |
| Linker veneers (`kind=import-stub`, `gate=link`, `importstub.py`) | Rewrite short — superseded | **Noted (2026-11-24):** no longer an issue. The old problem (674 anonymous stubs, 20% of the model budget at a 0% ceiling) is dissolved by the Architecture findings: stubs are fully identified from `.rel.plt` (695/695 named), excluded from the game-code denominator by the Scope decision, and never enter the model queue. Survives: `built_stub` as its own bucket (derived ≠ decompiled) and `importstub.py`'s byte re-derivation, now fed by the reloc-derived input set |
| Re-gate stored candidates (attempt log is history, not state) | Keep the principle | **Decided (2026-11-24):** the principle survives — a verdict is only as good as the gate that issued it (re-gate before believing), and the ledger is the only match authority — but the append-only log + sidecar index is **replaced**. **No separate store (revised 2026-11-25):** one canonical file per function, `wip/<module>/func_<addr>.cpp` — the single home for kept code (byte-passing-unreviewed + best near-miss), replaced by tooling only with a strictly closer result. Metadata lives in a **structured header** at the top of that file (an interim `wip/attempts.jsonl` → `wip-status.jsonl` store was considered and dropped: a shared sorted file conflicts across contributors and can drift from the files it points at; a header travels with its function). **Header lines are hash-bound, never trusted:** each line (`origin:`, `review:`) records `src=<sha256>` of the code *below* the header at the time it was written (the header is excluded from the hash so it can't contain itself); tooling compares it to the current code hash — a mismatched origin reads "modified since generation" (git blame says who/when), a mismatched review is stale. Hand edits are therefore allowed and harmless: they can make metadata stale, never wrong. **Gate verdicts are never stored** — re-gating `wip/` + `src/` is cheap and is the only source of verdicts and closeness (length delta, diff words); an optional git-ignored local cache may memoise them. **Attempt counts / caps** for functions with no kept file (nothing worth keeping) live in a git-ignored local cache — they are a per-machine spending concern, not shared project state. The decomp loop's skip-set is exactly `wip/` ∪ `src/`; nothing in `wip/` ever marks anything done. Header provenance: model/prompt/gate fingerprints only — **no benchmarking fields** (no token/cost/run-id accounting). A validator (`validate.py` / CI) checks that the header parses, sits first in the file, has well-formed hashes, and never appears in `src/`; it reports stale hashes but does not fail on them (staleness is normal mid-work). Example:<br>`// wip: func_60501848`<br>`// origin: model=small-model-x prompt=77d0… src=41aa…`<br>`// review: model=strong-model-y rules=c3e9… src=9f2c… verdict=pass`<br>`//   - local v could be named after its field once the type is known`<br>The old backlog (`log.jsonl`, `index.json`, stored candidates) is **wiped, not archived** — treat it as never having existed |
| Repair a near miss (`--repair`) | Keep the mechanism; prompts rewritten later | **Decided (2026-11-24):** **scrapped entirely** — `repair.py` and the whole repair path are not carried into the new tooling. Rationale: the mechanism was built around the old candidate bank (now wiped) and a purely diff-driven monotonicity metric that conflicts with the readability gate; if a near-miss-edit workflow ever proves useful again, rebuild it from scratch against `wip/` |
| Benchmark experiments (fixed eval set, variants) | Keep unchanged | **Decided (2026-11-24):** **scrapped**, along with the `runs/` per-run reports — fixed eval sets, dev/holdout splits, and variant-attribution tooling (`benchmark.py`/`experiment.py`) are not carried over. The subsystem guarded the flag-tuning workflow (closed) and templates (scrapped), and the model loop's role is open decision #6. Verdicts are recomputable by re-gating `wip/` + `src/` and provenance lives in the `wip/` file headers (see "Re-gate stored candidates"), so any future comparison tooling is a cheap rebuild over data we already keep; per-run cost totals, if ever wanted, are loop stdout / local scratch under `baserom/work/`, not a designed store |
| Aligned feedback (`--aligned-feedback`, gate disasm block) | Keep | **Decided (2026-11-24):** scrap our own renderer entirely — the `--aligned-feedback` prompt rendering, the A/B scaffolding, *and* the gate's decoded disasm block are all dropped in the tooling revision. The bytegate keeps only what it alone can do: the authoritative byte verdict + closeness metrics (length delta, diff words — pure byte math, no disassembly). Human-facing diffs defer to **asm-differ** (capstone-based — decodes our full ARMv8-A FP/NEON set, verified; ARM32 proven in pret projects; already pinned by viking for `check_mismatch`; decomp.me's native diff backend, matching the review-UI aspiration). **objdiff evaluated and rejected as the differ for ARM32:** its ARM decoder (unarm 2.3.0) covers only ARMv4–v6K + VFPv2 and would mis-decode our ~1,259 ARMv8-A FP/NEON functions; we keep emitting its **Report v2 JSON** for decomp.dev progress tracking only (`report.py` already does — no diff view). Revisit objdiff-the-differ if unarm gains ARMv8 coverage. Tooling-phase caveat: asm-differ diffs by symbol; the symbol-less nx2elf reference gets names from the viking fork's `fl` file |
| Inline-assembly rule | Keep; joins the no-fixed-offsets rule as hard gates | **Decided (2026-11-24):** rule text unchanged — the only allowed `asm` is a symbol binding on a declarator (`... f(void) asm("mangled.name");`, emits nothing); everything else including the empty barrier (`asm volatile("" ::: "memory")`) stays banned, rejected pre-gate. **Elevated to the top-of-document hard-rules block** in the new AGENTS.md, alongside zero-tolerance-on-fixed-offsets. Enforcement widens: pre-gate rejection for generated work *plus* an explicit human-review checklist line for `wip/`→`src/` promotions. **Binding exception kept**, with a documented preference order: pipeline-generated declarations first (demangled MHXX signatures + forward declarations mangle correctly for the vast majority of cases — see Phase 0), binding as last resort for the undeclarable residue (thunks, cross-TU local statics, non-identifier names). Constraint that keeps bindings honest: placeholder types must be ABI-equivalent (call-site codegen follows the declared signature) |
| Validation / definition of done | **Rewrite** — byte match AND typing/readability | **Decided (2026-11-25):** **Done = the function is in `src/`.** Promotion from `wip/` requires (1) a byte-gate pass under the current pin, (2) zero hard-rule findings from the rule checker, (3) human sign-off — the promoting commit. Model review and naming findings are **advisory**: they order the review queue, never gate or approve. Following lemiur, only mechanically checkable rules may gate (*"a rule nobody can check turns 'matched' into an argument"*). **Rule checker:** built on `clang-query` / `clang-tidy` / `libclang` from the pinned auxiliary modern LLVM (see "Environment & pins" — revised 2026-11-25 from the 4.0.1-bundled tools; richer matchers, same AST for our C-style bodies), not regex — AST matchers reliably catch fixed-offset access (`*(T*)((char*)p + N)`), any `asm` other than a declarator binding, `volatile` locals, `register`; regex is kept only for lexical checks (placeholder / address-like names — advisory, lemiur R7 — comments, `#if 0`). R17 (no fake code) is mostly judgment: the checker catches crude cases, the model review flags subtle ones (odd temporaries, statement reorders, meaningless `if`/`do-while(0)`, signedness games), the human decides at promotion. **No "candidate" status is stored** anywhere (ledger stays matched/unmatched): "ready for review" is derived by tooling — the `wip/` file passes the gate now, the checker is clean, and the file's `review:` header line has `src=` equal to the current code hash. **Review record:** the `review:` line(s) in the `wip/` file's structured header (see "Re-gate stored candidates"), bound to the hash of the code below the header (any code edit makes the review stale automatically — no invalidation step); the promotion tool strips the header, so `src/` carries no metadata and the rule checker ignores exactly that block. **Model roles:** the decomp prompt carries only a tiny core (reader test + hard bans, ~3–5 lines) to stay usable by small/cheap models; checker-enforced rules are delivered **just-in-time** as retry feedback (only the rule that fired, one line + a short wrong→right example); judgment rules go to an occasional review pass by a stronger model. A model readability pass (rename, fold temporaries, reshape loops) is acceptable when the gate re-verifies identical bytes. **Progress reports two numbers:** bytes matched (`src/` + gate-passing `wip/`) and matched (`src/`, the headline). **Follow-ups:** (a) choose the adopted lemiur `[match]` rules adapted to clang 4.0.1/C++17 and write a matcher per rule; (b) build the checker first, run it on real generated output, and promote only the most frequent offenders into the core prompt — prompt lines justified by data; (c) **manual authoring tool** (tooling phase) — e.g. `tools/wip.py edit <addr>`: seeds the `wip/` file from the Ghidra draft with an `origin: manual` line, re-gates on save with the aligned got/want diff (a local decomp.me loop), runs the rule checker live, and rewrites the header on request. It and `run.py` emit the same header format — two producers of one artifact; it is the convenient path, not a required one (hand edits stay legal because the header is hash-bound) |
| Workflow conventions | Revise — type-first workflow, symbol acquisition phase, contribution flow | **Decided (2026-11-25):** **File granularity:** `wip/` = one function per file, by address (`wip/<module>/func_<addr>.cpp`, disposable work units with the structured header); `src/` = **reconstructed translation units** — one file per class / original source file (e.g. `src/nEnemy/cEm001.cpp`), as the original was written and as a reader wants it. Promotion moves the function (header stripped) into its TU file; the bytegate still verifies per function (extraction by symbol), so multi-function TUs need no gate change. Supersedes the old one-function-per-file `src/` layout, which existed only because we had no symbols — Phase 0 donors now supply class/module structure. **Modules** come from Phase 0 symbol evidence (DTI namespace/prefix map, 3DS CRO module names), never guessed; a function with no evidence stays unassigned. **Types first** (operationalises decision #4): a function is eligible only when every type it touches is declared in `include/`; each type declared once; unknown regions are padding with `static_assert` on offsets/size; adding a field is a normal part of matching a function and lands in the same PR; any header change re-gates all of `src/` in CI. **Phase ordering:** symbol acquisition (Phase 0) precedes bulk decomp; early contributors work on types and tooling. **Dual workflows, one gate:** `run.py` and the manual authoring tool both produce the same headered `wip/` file; promotion is identical for both (gate + checker + human); no source is trusted because a model wrote it. **Near-miss bank** dropped as a concept — the canonical `wip/` file replaces it. **Contribution flow:** small focused PRs (one function, or one class's worth); no disassembly in code, comments, or commit messages; AI vendor/model disclosed in commit messages; human review before any PR (nnware's rules). **Promotion review:** a `wip/`→`src/` PR needs approval from a designated reviewer group (CODEOWNERS + branch protection); ideally a reviewer other than the author, not strictly required; the repository owner may self-approve. **Claims:** no claims protocol — an open **draft PR** touching a function is the claim; stale drafts are auto-closed after an inactivity window (stale-bot; window TBD), which releases the claim. Revisit if contributors start colliding. **Tests:** unchanged — `tests/<tool>/`, stdlib `unittest`, `python3 tools/run_tests.py` |
| Commit & change hygiene | Keep | **Decided (2026-11-25):** **Unit of change:** one function or one class's worth, plus the header fields it needs. **Readability changes are wanted, not forbidden** (replaces "don't improve unrelated code"): renames, placeholder→real types, `func_`→symbol in `src/` are legitimate work as names arrive, but go in **their own PRs, never mixed into a promotion PR**, and every touched function must re-gate byte-identically (CI already re-gates `src/` on header changes). Use `clang-rename` / `clang-reorder-fields` for tree-wide renames rather than text substitution. **Formatting:** replaces "don't reformat" — a committed `.clang-format` enforced in CI using the auxiliary LLVM toolchain (see "Environment & pins"), so formatting is never a judgement call. **`__LINE__` hazard — checked (2026-11-25):** Capcom game code does not embed `__LINE__`: rodata holds no Capcom source paths, and every line-carrying call site belongs to third-party code — NEX OnlineCore (~750 sites in ~510 functions, `f(file, line, 0xE00000xx, 0)`, 0x6122xxxx–0x613xxxxx) and Nintendo's curl port (all 17 `nndetailDiagAbortFormatImpl` calls, 0x613d75xx–0x613d84xx); Capcom's asserts are compiled out of the release build. So **layout is not byte-relevant for game code** and `.clang-format` applies freely there. **Exception — reconstructed SDK/OSS sources keep their original line numbers:** pin each assert site with `#line N` (or an explicit line constant in the reconstructed macro) and exclude those files from formatting. This includes headers inlined into game code: 3 Capcom sites (0x60816xxx) inline NEX `InstanceTable.h` line 71, which the NEX reconstruction in `ref/` (27 lines, no `__LINE__`) cannot reproduce as-is. Residual uncertainty: a bare `__LINE__` without `__FILE__` would leave no string to find — no evidence of one, and re-gating catches any breakage either way. **Commit messages:** no disassembly or byte dumps; disclose AI vendor/model when used; promotion commits name the promoted addresses/symbols so `git log` answers "when was X matched". **Merge strategy:** promotion PRs (new matches) are **squash-merged** — one commit per promotion, authored by the contributor, keeps "the promoting commit is the sign-off" exact for blame. Rename/restructure PRs are **merged with history** (no squash) so the individual refactor steps stay inspectable; each commit in such a PR must build and re-gate clean on its own (bisectable) |
| Repository hygiene | Keep; strengthen with license/public-early stance | **Decided (2026-11-25):** keep the existing rules (no game data or anything derived from the binary; no decompiler/disassembler output; `baserom/` ignored wholesale). Repo is already public; **no** extra license stance and **no** allowed/forbidden list — the rules stay short. AGENTS.md and `docs/` are to be cleaned up and consolidated. **Snippets in docs:** one line alongside the no-proprietary-code/asm rule — short illustrative instruction snippets are allowed in docs, but never tied to real function names. **Data:** original data/assets are never tracked; constant tables and assets a TU needs are **extracted from the contributor's baserom at build time** (tooling not yet built — prerequisite for the linked build). **CI:** there is no hosted CI yet — the "CI" in this plan means the Python script suite run locally (gate, `validate.py`, checker, tests); fine for now, since public runners can't hold the baserom anyway. Future idea once a linker works: compare the hash of the linked build against a committed record of the original's hash (a hash is not game data), so a public runner could verify without the binary; a per-function variant (committed hashes of normalised reference bodies) could do the same before a full link exists |
| References | Keep; add the letter, debugging.games, skill repo | **Decided (2026-11-25):** regrouped by role, flat and short. **Dependencies** (pinned; see "Environment & pins"): viking (our AArch32 fork), nx2elf, nnsdk, NintendoSDK-NEX (reference/headers). **Name & data sources:** morerokk/MHGURecomp (behavioural reference, `docs/research/` struct notes), Fexty12573/forge (MHGU data-structure hints; GCC homebrew, not a compiler option). **Inspirations and references** (one flat list): lemiur/Game-Decompilation-Skill-For-Claude (decomp-code-rules — simple mention), OdysseyDecomp, open-ead/sead, Lego City Undercover decomp, nnware (AGENTS/CONTRIBUTING), pret / zeldaret, sm64ds-decomp, sotn-decomp, ssbu-decomp, decomp.me. **Dropped:** the open letter, debugging.games, nx-decomp-tools (superseded by viking), reccmp (MSVC/x86), asm-differ (comes via viking) |
| Open questions / TODO | Reset — new questions per open decisions above | pending |
