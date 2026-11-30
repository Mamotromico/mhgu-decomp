# Workflow

How a function goes from unknown bytes to decompiled code in `src/`. The rules being
enforced are in [AGENTS.md](../AGENTS.md); PR mechanics are in
[CONTRIBUTING.md](../CONTRIBUTING.md).

## Overview

```
ledger ─► wip/<module>/func_<addr>.cpp ─► gate + rule checker ─► human sign-off ─► src/
             ▲                │
             └── edit, re-gate┘
```

- **One artifact.** Every contributor, human or model, produces the same thing: a
  headered `wip/` file. No source is trusted because of who or what wrote it.
- **One gate.** bytegate is the only authority on a match (see
  [architecture.md](architecture.md#gates-and-diffs)).
- **The queue is the ledger minus `wip/` and `src/`.** Anything in `wip/` is open to
  anyone; nothing in it counts toward progress.

## Before starting a function

- **Types first.** A function is ready to work on when every type it touches is
  declared in `include/`. Adding a field is a normal part of matching a function and
  lands in the same change. Any header change re-gates all of `src/`.
- **Partial structs.** A type whose layout is only partly known declares the unknown
  regions as padding and pins the known layout with `static_assert` on `offsetof` and
  `sizeof`. Layouts are explored in Ghidra or in notes, never in the tree.
- **Declarations.** Callees are declared from generated declarations first (demangled
  signatures and forward declarations, see [symbols.md](symbols.md)). A symbol binding,
  `... f(void) asm("mangled.name");`, covers only what cannot be declared: thunks,
  cross-TU local statics, and names that are not identifiers.
- **Placeholder types are ABI-equivalent** to the original, because call-site code
  follows the declared signature.
- **Calls to functions not yet decompiled** need only a declaration. The gate resolves
  the relocation against the ledger, so no stub or link is needed.

## The `wip/` file

One function per file: `wip/<module>/func_<addr>.cpp`, where the module comes from the
entry's ledger `unit`, or is `unassigned` (see [ledger.md](ledger.md#units)). The file holds the best readable version so
far, whether it matches or not; it is replaced only by a strictly closer result.

### Header

The file starts with a structured comment. It is the only metadata store.

```cpp
// wip: func_60501848
// origin: model=small-model-x prompt=77d0… src=41aa…
// review: model=strong-model-y rules=c3e9… src=9f2c… verdict=pass
//   - local v could be named after its field once the type is known
```

- **Hash-bound.** Each `origin:` and `review:` line records `src=<sha256>` of the code
  below the header. A mismatch means the code changed since that line was written:
  the origin is "modified since generation", the review is stale. Hand edits are
  legal; they can make metadata stale, never wrong.
- **Provenance only.** Model, prompt and rule-set fingerprints. Hand-written files use
  `origin: manual`.
- **No verdicts.** Gate results are recomputed by re-gating, never stored.
  Attempt counts and similar per-machine data live in a git-ignored local cache.
- **Validated** by `validate.py`: the header parses, comes first, has well-formed
  hashes, and never appears in `src/`. Stale hashes are reported, not failed.

## Producing a `wip/` file

### By hand

The planned `wip.py edit <addr>` seeds the file from the Ghidra draft, re-gates on
every save with an aligned diff, runs the rule checker, and rewrites the header. It is
a convenience: editing the file directly is equally valid.

### By model

A model is one more contributor. It writes the same file, under the same rules, and
its output goes through the same promotion.

- **Context:** annotated disassembly first, plus reference bytes, callees and
  declarations. Ghidra's decompiler output is not given to the model.
- **Prompt:** a core of a few lines (the reader test and the hard bans), so small
  models stay usable.
- **Feedback:** when the rule checker fires, only that rule is fed back, one line plus
  a short wrong → right example. A gate mismatch feeds back the diff.
- **Review:** an occasional pass by a stronger model records a `review:` line. It is
  advisory: it orders the review queue but never gates or approves.
- **Readability passes** (renaming, folding temporaries, reshaping loops) are welcome
  whenever the gate re-verifies identical bytes.

**Open:** the decompiling tool that replaces the old loop (removed in the restart):
one tool, ideally visual, for both model runs and manual work. Its queue order,
prompts and use of the checker are still to be decided.

Lesson from the old loop: each function's context bundle held its own copy of the
whole 20.9 MB `.text` block instead of the function's bytes, and 30,108 bundles took
179 GB. The new tool keeps per-function bytes only, or reads them from one shared copy
of the executable.

## Rule checker

Only mechanically checkable rules gate promotion. The checker runs on the LLVM 20 AST
tooling (`clang-query`, `clang-tidy`, `libclang`), and ignores the `wip/`
header.

| Check | Method |
| --- | --- |
| Fixed-offset access (`*(T*)((char*)p + N)`) | AST |
| Any `asm` other than a symbol binding | AST |
| `volatile` locals, `register` | AST |
| Placeholder or address-like names | Lexical, advisory |
| Comments, `#if 0` | Lexical |

Fake code that no matcher catches (odd temporaries, reorders, empty blocks) is
flagged by model review and decided by the human at promotion.

The rules adapt lemiur's `decomp-code-rules` (CC BY 4.0, attributed). **Open:** which
of its `[match]` rules apply to clang 4.0.1 and C++17, one matcher per rule.

## Definition of done

**A function is decompiled when it is in `src/`.** Promotion requires:

1. a gate pass under the current pin
2. zero rule-checker findings
3. human sign-off; the promoting commit is the sign-off

A file is **ready for review** when it passes the gate now, the checker is clean, and
its `review:` hash matches the current code. This is derived on demand, never stored.

The promotion tool moves the function into its translation unit in `src/` and strips
the header. `src/` holds decompiled code only, with no metadata.

## After promotion

- **Readability changes** (renames, real types replacing placeholders, `func_` →
  real names) are welcome. They go in their own changes, never mixed with a
  promotion, and every touched function must re-gate byte-identically.
- **Tree-wide renames** use `clang-rename` and `clang-reorder-fields`, not text
  substitution.
- **Formatting** follows `.clang-format`. Reconstructed SDK and open-source code is
  exempt (see [binary.md](binary.md#__line__)).

## Checks before reporting work

Run, locally:

- the gate on every touched function
- `validate.py`
- the rule checker
- `python3 tools/run_tests.py`

There is no hosted CI: public runners cannot hold the game's executable.

Planned: verification without the executable, by comparing against committed hashes
(a hash is not game data). Before a full link exists, the hashes are of normalized
reference function bodies; once the build links, a single hash of the original image.
