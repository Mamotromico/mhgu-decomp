"""Re-gate every function in ``src/``: after a header change, or under a candidate compiler.

``src/`` holds only code that passed the gate (``docs/workflow.md``). A function there
that stops matching is a regression, whatever caused it: a header change that altered
its bytes, or a different compiler profile. This tool finds them.

For each ``.cpp`` under the given paths (default ``src/``) it compiles the file once,
then gates every function the object defines against the ledger entry of the same name,
with the same comparison as ``bytegate.py`` (in-process, through its ``gate_function``).
A defined function the ledger does not know is a failure too: ``src/`` holds only
ledger functions. Nothing is stored; objects go to a git-ignored work directory.

Usage::

    # Re-gate all of src/
    python3 tools/ledger/revalidate.py

    # A candidate compiler profile, or an unpacked compiler before the devcontainer is
    # rebuilt (see docs/compiler.md -> Changing the pin)
    python3 tools/ledger/revalidate.py --toolchain config/other.json
    python3 tools/ledger/revalidate.py --clang /path/to/bin/clang

    # Part of the tree, in parallel, with machine-readable output
    python3 tools/ledger/revalidate.py src/nEnemy --jobs 8 \\
        --report baserom/work/revalidate.json --tsv baserom/work/revalidate.tsv

Exit codes::

    0  every gated function matches (or there is nothing to gate)
    1  one or more failures: mismatch, compile error, or a function not in the ledger
    2  usage / setup error (missing ledger, NSO, or compiler)
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools" / "ledger"))

import bytegate  # noqa: E402
import gotmap  # noqa: E402
import refcache  # noqa: E402
from ledgerlib import read_entries  # noqa: E402

DEFAULT_LEDGER = REPO / "config" / "main" / "ledger.tsv"
DEFAULT_SRC_ROOT = REPO / "src"
DEFAULT_TOOLCHAIN = REPO / "config" / "toolchain.json"
DEFAULT_NSO = REPO / "baserom" / "main.nso"
DEFAULT_INVENTORY = bytegate.DEFAULT_INVENTORY
DEFAULT_BUILD_CONFIG = REPO / "config" / "build.json"
DEFAULT_WORK = REPO / "baserom" / "work" / "revalidate"


class SetupError(Exception):
    """A usage/setup problem (missing profile, compiler, or NSO): exit code 2."""


# --- pure helpers (unit-tested) -------------------------------------------------------

def sources(paths: list[Path]) -> list[Path]:
    """Every ``.cpp`` file named or under the given paths, sorted and without duplicates."""
    found: set[Path] = set()
    for p in paths:
        if p.is_dir():
            found.update(f for f in p.rglob("*.cpp") if f.is_file())
        elif p.suffix == ".cpp" and p.is_file():
            found.add(p)
    return sorted(found)


def record(source: Path, name: str, *, addr: str = "", ok: bool = False,
           status: str = "error", diff_count: int | None = None,
           diff_words: list[dict] | None = None, detail: str = "") -> dict:
    """One result row: a gated function, or a failure that stopped it being gated."""
    return {"source": str(source), "addr": addr, "name": name, "ok": ok, "status": status,
            "diff_count": diff_count, "diff_words": diff_words or [], "detail": detail}


def summarize(results: list[dict]) -> dict[str, int]:
    """Count results by status; a match is counted by ``ok``, never by its status text."""
    counts: dict[str, int] = {}
    for r in results:
        key = "match" if r.get("ok") else str(r.get("status") or "error")
        counts[key] = counts.get(key, 0) + 1
    return counts


def format_counts(counts: dict[str, int]) -> str:
    """One deterministic line, ``match`` first then the rest alphabetically."""
    order = sorted(counts, key=lambda k: (k != "match", k))
    return ", ".join(f"{k}={counts[k]}" for k in order)


def failures(results: list[dict]) -> list[dict]:
    """The results that are not a match, in input order."""
    return [r for r in results if not r.get("ok")]


def build_report(toolchain: str, clang: str, clang_version: str,
                 results: list[dict]) -> dict:
    """The machine-readable summary written by ``--report``."""
    return {"toolchain": toolchain, "clang": clang, "clang_version": clang_version,
            "total": len(results), "counts": summarize(results),
            "failures": failures(results)}


def write_tsv(path: Path, results: list[dict]) -> None:
    """One failure per line; matches are omitted."""
    lines = ["source\taddr\tname\tstatus\tdiff_count"]
    for r in failures(results):
        dc = "" if r.get("diff_count") is None else r["diff_count"]
        lines.append(f"{r['source']}\t{r['addr']}\t{r['name']}\t{r['status']}\t{dc}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")


def remap_include_flags(cflags: list[str], clang: str) -> list[str]:
    """Point a profile's libc++ ``-isystem`` entry at the override compiler's headers.

    ``--clang`` swaps only the binary; a profile still names the *installed* libc++
    path (e.g. ``/opt/clang-4.0.1/include/c++/v1``). When that directory does not
    exist but the override binary has a sibling ``include/c++/v1`` (an extracted
    tarball), the flag is repaired so ``<cstdint>`` et al. resolve. An installed
    profile is left untouched.
    """
    if "/" not in clang:
        return list(cflags)
    fallback = Path(clang).resolve().parent.parent / "include" / "c++" / "v1"
    if not fallback.is_dir():
        return list(cflags)
    out = list(cflags)
    for i in range(len(out) - 1):
        if out[i] == "-isystem" and out[i + 1].endswith("/include/c++/v1") \
                and not Path(out[i + 1]).is_dir():
            out[i + 1] = str(fallback)
    return out


def effective_profile(toolchain_path: Path, clang_override: str | None) -> dict:
    """Load the compiler profile and apply ``--clang``; the profile file is not modified."""
    try:
        data = json.loads(Path(toolchain_path).read_text())
    except (OSError, json.JSONDecodeError) as e:
        raise SetupError(f"bad toolchain profile {toolchain_path}: {e}")
    data["_source"] = str(toolchain_path)
    if clang_override:
        data["clang"] = clang_override
        data["cflags"] = remap_include_flags(data.get("cflags", []), clang_override)
    return data


# --- impure steps ---------------------------------------------------------------------

def resolve_clang(toolchain: dict) -> str:
    """The compiler binary a profile names, resolved to an executable path."""
    name = toolchain.get("clang", "clang")
    found = shutil.which(name) if "/" not in name else (name if Path(name).exists() else None)
    if not found:
        raise SetupError(
            f"compiler not found: {name}\n"
            f"  the {Path(toolchain.get('_source', 'profile')).name} profile expects it to be "
            f"installed.\n  Rebuild the devcontainer, or point at a local build with --clang PATH.")
    return found


def clang_version(clang: str) -> str:
    try:
        out = subprocess.run([clang, "--version"], capture_output=True, text=True,
                             check=False)
    except OSError:
        return ""
    text = out.stdout or out.stderr
    return text.splitlines()[0] if text else ""


def object_path(src: Path, work: Path) -> Path:
    """Where ``src``'s object goes: its path under the repo, mirrored under ``work/obj``."""
    try:
        rel = src.resolve().relative_to(REPO)
    except ValueError:
        rel = Path(src.resolve().name)
    return work / "obj" / rel.with_suffix(".o")


def gate_source(src: Path, *, ctx: bytegate.GateContext, toolchain: dict,
                build_config: Path, work: Path) -> list[dict]:
    """Compile one file and gate every function it defines; one result per function."""
    obj = object_path(src, work)
    try:
        bytegate.compile_source(src, obj, toolchain, build_config, capture=True)
    except bytegate.CompileError as e:
        return [record(src, "", status="compile-error", detail=e.output.strip()[-400:])]
    try:
        names = bytegate.defined_functions(obj)
    except bytegate.ElfError as e:
        return [record(src, "", status="elf-error", detail=str(e))]

    results = []
    for name in names:
        entry = ctx.by_name.get(name)
        if entry is None:
            results.append(record(src, name, status="not-in-ledger"))
            continue
        if entry["kind"] != "function":
            results.append(record(src, name, addr=entry["addr"], status="not-a-function",
                                  detail=f"the ledger kind is {entry['kind']}"))
            continue
        detail = ""
        try:
            body = ctx.extent(entry)
        except ValueError as e:
            body, detail = None, str(e)
        try:
            g = bytegate.gate_function(obj, entry, ctx, body)
        except bytegate.ElfError as e:
            results.append(record(src, name, addr=entry["addr"], status="elf-error",
                                  detail=str(e)))
            continue
        span = min(len(g["patched"]), len(g["ref"]))
        diff_count = sum(1 for i in range(span) if g["patched"][i] != g["ref"][i])
        results.append(record(src, name, addr=entry["addr"], ok=g["ok"], status=g["status"],
                              diff_count=diff_count,
                              diff_words=bytegate.diff_words(g["patched"], g["ref"]),
                              detail=detail or "; ".join(w for _o, w in g["unresolved"])))
    return results


def run(files: list[Path], *, ctx: bytegate.GateContext, toolchain: dict,
        build_config: Path, work: Path, jobs: int = 1) -> list[dict]:
    """Gate every file; results come back in file order regardless of ``jobs``."""
    def one(src: Path) -> list[dict]:
        return gate_source(src, ctx=ctx, toolchain=toolchain, build_config=build_config,
                           work=work)

    if jobs > 1 and len(files) > 1:
        # Build the shared GOT/PLT caches once before fanning out, so parallel gates
        # never race to write them.
        try:
            gotmap.symbol_stubs(ctx.nso, ctx.stub_cache)
        except (gotmap.GotError, OSError, ValueError):
            pass
        ctx.slots()
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            per_file = list(pool.map(one, files))
    else:
        per_file = [one(f) for f in files]
    return [r for rs in per_file for r in rs]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="*", type=Path,
                    help="files or directories to re-gate (default: src/)")
    ap.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    ap.add_argument("--toolchain", type=Path, default=DEFAULT_TOOLCHAIN,
                    help="compiler profile (default: the pinned one)")
    ap.add_argument("--clang", default=None,
                    help="override the profile's compiler binary (e.g. an extracted "
                         "tarball before the devcontainer is rebuilt)")
    ap.add_argument("--nso", type=Path, default=DEFAULT_NSO)
    ap.add_argument("--inventory", type=Path, default=DEFAULT_INVENTORY)
    ap.add_argument("--build-config", type=Path, default=DEFAULT_BUILD_CONFIG)
    ap.add_argument("--stub-cache", type=Path, default=bytegate.DEFAULT_STUB_CACHE)
    ap.add_argument("--jobs", type=int, default=1, help="files compiled in parallel")
    ap.add_argument("--work", type=Path, default=DEFAULT_WORK)
    ap.add_argument("--report", type=Path, default=None,
                    help="write the machine-readable summary here (JSON)")
    ap.add_argument("--tsv", type=Path, default=None,
                    help="write one failure per line as TSV here")
    ap.add_argument("--show-diffs", type=int, default=10, metavar="N",
                    help="print the first N failures with their differing words")
    args = ap.parse_args(argv)
    if args.jobs < 1:
        ap.error("--jobs must be >= 1")

    files = sources(args.paths or [DEFAULT_SRC_ROOT])
    if not files:
        print("revalidate: no source files; nothing to gate")
        return 0
    for path, what in ((args.ledger, "ledger"), (args.nso, "NSO"),
                       (args.inventory, "inventory")):
        if not path.exists():
            print(f"error: missing {what} {path}", file=sys.stderr)
            return 2

    try:
        toolchain = effective_profile(args.toolchain, args.clang)
        clang = resolve_clang(toolchain)
        text = refcache.load_or_build(args.nso).read_bytes()
    except SetupError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except refcache.RefError as e:
        print(f"error: cannot read the reference .text from {args.nso}: {e}", file=sys.stderr)
        return 2
    toolchain["clang"] = clang
    version = clang_version(clang)
    entries = read_entries(args.ledger, columns=bytegate.GATE_COLUMNS)
    ctx = bytegate.GateContext(entries, text, args.nso, args.stub_cache,
                               bytegate.inventory_spans(args.inventory))

    print(f"revalidate: {len(files)} source file(s)")
    print(f"  profile: {args.toolchain}")
    print(f"  clang:   {clang}  ({version})")
    print(f"  work:    {args.work}")
    print()

    results = run(files, ctx=ctx, toolchain=toolchain, build_config=args.build_config,
                  work=args.work, jobs=args.jobs)
    failed = failures(results)
    print(f"result: {format_counts(summarize(results)) or 'no functions'}")
    print(f"failures: {len(failed)}/{len(results)}")
    for r in failed[:max(0, args.show_diffs)]:
        dc = "-" if r["diff_count"] is None else r["diff_count"]
        print(f"  {r['source']}  {r['addr'] or '-':8}  {r['name'] or '-'}  "
              f"{r['status']}  diffs={dc}")
        for w in r["diff_words"][:4]:
            print(f"      +0x{w['offset']:x}  got {w['got']}  want {w['want']}")
        if r["detail"]:
            print(f"      {r['detail'].splitlines()[-1]}")
    if len(failed) > args.show_diffs:
        print(f"  ... {len(failed) - args.show_diffs} more (raise --show-diffs or use --tsv)")

    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(
            build_report(str(args.toolchain), clang, version, results),
            indent=2, sort_keys=True) + "\n")
        print(f"report: {args.report}")
    if args.tsv is not None:
        write_tsv(args.tsv, results)
        print(f"tsv:    {args.tsv}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
