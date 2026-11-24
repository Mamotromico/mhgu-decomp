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

## Restart mechanics (agreed)

- [ ] Clear and rebuild the ledger (`config/main/ledger.tsv` + generated state).
- [ ] Delete all current `src/**/*.cpp` (and any banked candidates that violate the new rules).
- [ ] Revise tooling — most of `tools/` survives (gate, ledger infra, loop, tests);
      prompts/templates that encode fixed-offset patterns do not.
- [ ] Redo the decompilation from scratch under the new rules.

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
| 1 | License | Keep GPL-3.0 / switch to CC0 (letter's recommendation; standard for matching decomps, maximizes cross-project reuse; trivial to change now, hard once contributors join) | open |
| 2 | MHXX symbol file | What format is the debugging.games dump? How to map JP-build symbols onto the MHGU update build (byte-signature matching, BinDiff/Diaphora-style)? | open |
| 3 | New "definition of done" | Byte match + typed members + naming + relocation check; what exactly is the readability bar, and who/what enforces it? | open |
| 4 | Fixed-offset escape hatch | Are there *any* legitimate fixed-offset cases (e.g. genuinely untyped scratch access)? Letter says hard rule; exact wording TBD | open |
| 5 | Ledger schema | Rebuild from scratch — keep the partition model? Add per-entry typing/readability state? | open |
| 6 | Model-loop role | Keep the LLM loop under the new rules (rewritten prompts, no offset templates)? What changes in the gate? | open |
| 7 | lemiur's Game-Decompilation-Skill-For-Claude | Review later for anything worth borrowing (user's workflow is script-driven) | parked |
| 8 | Generated-vs-reviewed tiers | Letter implies unreadable output shouldn't count as matched at all — collapse the tier system? **Leaning:** keep a "generated/candidate" tier (byte-matched, not yet human-reviewed) that only becomes *match* after review | open — inclined to keep a candidate tier |

## AGENTS.md section review log

Reviewing section by section; dispositions recorded here as decided.

| AGENTS.md section | Proposed disposition | Decision |
| --- | --- | --- |
| What this project is | Keep, add readability/contribution framing | pending |
| Core principles | **Rewrite** — add "typed members, never fixed offsets", "readability is a gate criterion"; delete "byte-match first, readability second" | **Agreed** — rewrite with the readability-first framing ("readability comes first; byte matching is the validation") + no-fixed-offsets rule; old principle 5 deleted |
| README is human-facing | Keep (orthogonal workflow convention) | pending |
| Generated vs. reviewed code | Delete or collapse — no unreadable tier under new rules | **Open** — leaning to keep a "generated/candidate" tier: byte-matched output counts as *candidate* and becomes *match* only after human review |
| Environment & pins | Keep unchanged | pending |
| Architecture (confirmed) | Keep unchanged | pending |
| Compiler & runtime (pin, residuals, config search) | Keep as evidence; reframe "source shapes" — delete offset-teaching templates, keep compiler-behavior facts | **Agreed** — scrap ALL current templates; rework templates later under the new rules |
| Veneers / re-gate / repair / benchmark / aligned feedback | Keep, revise for new gate criteria | pending |
| Inline-assembly rule | Keep; joins the no-fixed-offsets rule as hard gates | pending |
| Validation / definition of done | **Rewrite** — byte match AND typing/readability | pending |
| Workflow conventions | Revise — type-first workflow, symbol acquisition phase, contribution flow | pending |
| Commit & change hygiene | Keep | pending |
| Repository hygiene | Keep; strengthen with license/public-early stance | pending |
| References | Keep; add the letter, debugging.games, skill repo | pending |
| Open questions / TODO | Reset — new questions per open decisions above | pending |
