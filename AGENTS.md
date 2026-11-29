# AGENTS.md

Operating instructions for coding agents and any other automated contributor working
on mhgu-decomp. This file holds rules and pointers only. Facts, evidence and design
live in [`docs/`](docs/); contribution mechanics live in
[CONTRIBUTING.md](CONTRIBUTING.md).

## What this project is

A matching decompilation of *Monster Hunter Generations Ultimate* for the Nintendo
Switch. The target is the game's executable from the latest title update: AArch32 (ARM
mode), compiled with a clang 4.0.1 pin. Only Capcom's code (MHGU game logic and MT
Framework) is decompiled. Library code linked into the executable is classified and
filled in from outside sources.

The project is readability-first and built for outside contributors. It is public and
licensed GPL-3.0. See [docs/architecture.md](docs/architecture.md) for the overview.

## Principles

1. **Readability comes first; byte matching is the validation.**
2. **The binary is the final arbiter.** Byte-matching is the standard.
3. **Identical bytes alone are not a match.** The code must also follow the typing and
   readability rules.
4. **Typed members, never fixed offsets.** Good types make the code readable and make
   matching faster.

## Hard rules

These are not negotiable. Tooling enforces most of them, and a change that breaks one
is rejected regardless of its byte match.

1. **Never commit game data or anything derived from the binary.** This includes
   decompiler and disassembler output, Ghidra drafts and memory dumps, and it extends
   to issues, PR attachments and logs. The contributor's own copy lives under
   `baserom/`, which is git-ignored.
2. **No fixed offsets.** Game structures are accessed through typed members, never
   through offset arithmetic. Each type is declared once in `include/`; unknown regions
   are declared as padding.
3. **Inline assembly is limited to symbol bindings**: `... f(void) asm("mangled.name");`
   on a declarator. Every other `asm`, including the empty barrier
   `asm volatile("" ::: "memory")`, is rejected.
4. **No fake code.** No temporaries, statement reorders, empty control blocks or
   signedness tricks that exist only to coerce bytes.
5. **Only the gate declares a match.** Never report a function as matching unless the
   gate has said so for the current source.
6. **Pinned tooling does not change** without explicit approval from the project owner.
7. **No disassembly or byte dumps** in source, comments or commit messages. Docs may
   use short illustrative snippets that are not tied to real function names.

## How to work

- **Unit of change:** one function, or one class's worth, plus the types it needs.
- **Use real names and types where they exist.** Before adding a placeholder, check
  `include/` and the symbol pipeline's output (see [docs/symbols.md](docs/symbols.md)).
- **Work in `wip/`.** Each function in progress is one file,
  `wip/<module>/func_<addr>.cpp`, starting with the structured header described in
  [docs/workflow.md](docs/workflow.md). Hand edits are legal; the header is hash-bound.
- **Promotion to `src/`** requires a gate pass, a clean rule checker and human sign-off.
  A human reviews the work before any PR is opened.
- **Readability changes** (renames, real types replacing placeholders) go in their own
  PRs. Every touched function must re-gate byte-identically. Tree-wide renames use
  `clang-rename`, not text substitution.
- **Compile only with `clang-4` / `clang++-4`**, through the flags in
  `config/toolchain.json`. The LLVM 20 tools (`clang-format-20`, `clang-tidy-20`,
  `clangd-20`) format, lint and index; they never compile.
- **Formatting:** apply `.clang-format` to game code. Reconstructed SDK and open-source
  code keeps its original line numbers and is not reformatted (see
  [docs/binary.md](docs/binary.md), `__LINE__`).
- **Mismatches are fixed in the source,** never by changing compiler flags. If no
  honest source shape matches, keep the best readable version in `wip/` with a note.
- **Read machine code** with Ghidra, `clang-4 -S`, `arm-none-eabi-objdump` or
  capstone. The pinned `llvm-objdump` mis-decodes ARM streams.
- **Ghidra** runs through the headless scripts. Its output is a draft and goes to the
  git-ignored `baserom/work/`.
- **Before reporting work as done,** run the gate, `tools/ledger/validate.py`, the rule
  checker and the tests (`python3 tools/run_tests.py`).
- **Commit messages** name the AI vendor and model when one was used. Promotion commits
  name the promoted addresses or symbols.
- **README.md is human-written.** Agents add short bullets only to its final section,
  "Agent notes for review".
- **Record new findings** in the matching file under `docs/`, not here.

## Where to find things

| Topic | Location |
| --- | --- |
| Overview, repository layout, environment and pins | [docs/architecture.md](docs/architecture.md) |
| Tools: what exists, how they group and relate | [docs/tools.md](docs/tools.md) |
| The game's executable: memory map, contents, imports, `__LINE__` | [docs/binary.md](docs/binary.md) |
| Compiler pin, identification evidence, codegen behaviour | [docs/compiler.md](docs/compiler.md) |
| Ledger, symbol naming, progress reporting | [docs/ledger.md](docs/ledger.md) |
| Donor builds and the symbol pipeline | [docs/symbols.md](docs/symbols.md) |
| `wip/` header, definition of done, rule checker | [docs/workflow.md](docs/workflow.md) |
| PR flow, claims, review, licensing | [CONTRIBUTING.md](CONTRIBUTING.md) |

## References

Details on each are in [docs/architecture.md](docs/architecture.md).

- **Dependencies:** open-ead/viking (our AArch32 fork), shuffle2/nx2elf, open-ead/nnsdk,
  open-ead/NintendoSDK-NEX
- **Name and data sources:** morerokk/MHGURecomp, Fexty12573/forge
- **Conventions and prior art:** lemiur's `decomp-code-rules`, OdysseyDecomp,
  open-ead/sead, Lego City Undercover decomp, open-ead/nnware, pret, zeldaret,
  sm64ds-decomp, sotn-decomp, ssbu-decomp, decomp.me
