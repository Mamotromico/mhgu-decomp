"""Drive the Ghidra inventory: seed function starts, export the inventory TSVs.

Both commands work on the project's annotated program, ``mhgu-decomp:/main.nso`` under
``baserom/ghidra/`` (see ``docs/symbols.md`` for how it was built). Nothing here imports
or re-analyses it.

``export`` (the default)
    Opens the program read-only and runs ``InventoryExport.java``, which writes five
    TSVs to ``baserom/work/inventory/`` (see ``docs/ledger.md``, Ghidra inventory). Fails
    when ``inventory.tsv`` holds no function.
``seed``
    Copies the project to ``baserom/ghidra/backups/<project>-<time>/``, then runs
    ``SeedFunctionStarts.java`` on the program with ``starts.tsv`` from
    ``tools/nso/function_starts.py``: missing starts become functions and the functions
    they split are re-flowed. This writes to the project.

Ghidra must not have the project open (its ``.lock`` file is checked). ``GHIDRA_HOME``
(default ``/opt/ghidra``) and ``GHIDRA_HEADLESS_MAXMEM`` (default ``8G``) are read from
the environment.

Usage::

    python3 tools/ghidra/inventory.py                 # export
    python3 tools/ghidra/inventory.py seed            # back up, then seed starts.tsv
    python3 tools/ghidra/inventory.py seed --no-backup --starts X.tsv
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent

DEFAULT_PROJECT_DIR = REPO / "baserom" / "ghidra"
DEFAULT_PROJECT = "mhgu-decomp"
DEFAULT_PROGRAM = "main.nso"
DEFAULT_OUT = REPO / "baserom" / "work" / "inventory"
DEFAULT_STARTS = REPO / "baserom" / "work" / "starts" / "starts.tsv"
DEFAULT_MAXMEM = "8G"

OUTPUTS = ("inventory.tsv", "inventory.nested.tsv", "inventory.gaps.tsv",
           "inventory.externals.tsv", "inventory.blocks.tsv")


class InventoryError(Exception):
    pass


def headless(ghidra_home: Path) -> Path:
    path = Path(ghidra_home) / "support" / "analyzeHeadless"
    if not os.access(path, os.X_OK):
        raise InventoryError(f"Ghidra not found at {ghidra_home} (set GHIDRA_HOME)")
    return path


def check_project(project_dir: Path, project: str) -> None:
    if not (project_dir / f"{project}.rep").is_dir():
        raise InventoryError(f"no Ghidra project {project} in {project_dir}")
    if (project_dir / f"{project}.lock").exists():
        raise InventoryError(f"{project} is open in Ghidra ({project}.lock exists); close it first")


def export_command(analyze: Path, project_dir: Path, project: str, program: str,
                   out: Path) -> list[str]:
    return [str(analyze), str(project_dir), project, "-process", program,
            "-noanalysis", "-readOnly", "-scriptPath", str(HERE),
            "-postScript", "InventoryExport.java", str(out)]


def seed_command(analyze: Path, project_dir: Path, project: str, program: str,
                 starts: Path) -> list[str]:
    return [str(analyze), str(project_dir), project, "-process", program,
            "-noanalysis", "-scriptPath", str(HERE),
            "-postScript", "SeedFunctionStarts.java", str(starts)]


def backup(project_dir: Path, project: str, stamp: str | None = None) -> Path:
    """Copy ``<project>.gpr`` and ``<project>.rep`` to ``backups/<project>-<stamp>/``."""
    stamp = stamp or time.strftime("%Y%m%d-%H%M%S")
    dest = project_dir / "backups" / f"{project}-{stamp}"
    if dest.exists():
        raise InventoryError(f"backup {dest} already exists")
    dest.mkdir(parents=True)
    shutil.copy2(project_dir / f"{project}.gpr", dest / f"{project}.gpr")
    shutil.copytree(project_dir / f"{project}.rep", dest / f"{project}.rep")
    return dest


def run_logged(cmd: list[str], log: Path, maxmem: str) -> None:
    log.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, GHIDRA_HEADLESS_MAXMEM=maxmem)
    with open(log, "w") as f:
        result = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, env=env)
    if result.returncode != 0:
        tail = log.read_text(errors="replace").splitlines()[-40:]
        raise InventoryError("Ghidra run failed (see {}):\n{}".format(log, "\n".join(tail)))


def row_counts(out: Path) -> dict[str, int]:
    """Data rows (header excluded) per output file; a missing file counts as -1."""
    counts = {}
    for name in OUTPUTS:
        path = out / name
        if not path.exists():
            counts[name] = -1
            continue
        with open(path, "rb") as f:
            counts[name] = max(sum(1 for _ in f) - 1, 0)
    return counts


def check_export(out: Path) -> dict[str, int]:
    counts = row_counts(out)
    missing = [name for name, n in counts.items() if n < 0]
    if missing:
        raise InventoryError(f"export did not write {', '.join(missing)} (see {out / 'inventory.log'})")
    with open(out / "inventory.tsv") as f:
        next(f, None)
        if not any(line.split("\t", 2)[1] == "function" for line in f):
            raise InventoryError("inventory.tsv holds no function: is the program analysed?")
    return counts


def do_export(args, analyze: Path) -> int:
    check_project(args.project_dir, args.project)
    args.out.mkdir(parents=True, exist_ok=True)
    for name in OUTPUTS:
        (args.out / name).unlink(missing_ok=True)
    print(f"exporting {args.project}:/{args.program} (read-only) to {args.out}")
    run_logged(export_command(analyze, args.project_dir, args.project, args.program, args.out),
               args.out / "inventory.log", args.maxmem)
    for name, n in check_export(args.out).items():
        print(f"  {name:<24}{n:>8} rows")
    return 0


def do_seed(args, analyze: Path) -> int:
    check_project(args.project_dir, args.project)
    if not args.starts.exists():
        raise InventoryError(f"{args.starts} not found: run tools/nso/function_starts.py first")
    if not args.no_backup:
        print(f"backed up to {backup(args.project_dir, args.project)}")
    log = args.starts.parent / "seed.log"
    print(f"seeding {args.project}:/{args.program} from {args.starts}")
    run_logged(seed_command(analyze, args.project_dir, args.project, args.program,
                            args.starts.resolve()), log, args.maxmem)
    for line in log.read_text(errors="replace").splitlines():
        if "SeedFunctionStarts.java>" in line:
            print("  " + line.split("SeedFunctionStarts.java>", 1)[1].strip())
    print(f"log: {log}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", nargs="?", choices=("export", "seed"), default="export")
    ap.add_argument("--project-dir", type=Path, default=DEFAULT_PROJECT_DIR)
    ap.add_argument("--project", default=DEFAULT_PROJECT)
    ap.add_argument("--program", default=DEFAULT_PROGRAM, help="program path in the project")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help="export directory")
    ap.add_argument("--starts", type=Path, default=DEFAULT_STARTS, help="starts.tsv to seed")
    ap.add_argument("--no-backup", action="store_true", help="seed without copying the project")
    args = ap.parse_args(argv)
    args.maxmem = os.environ.get("GHIDRA_HEADLESS_MAXMEM", DEFAULT_MAXMEM)
    try:
        analyze = headless(Path(os.environ.get("GHIDRA_HOME", "/opt/ghidra")))
        return do_seed(args, analyze) if args.command == "seed" else do_export(args, analyze)
    except InventoryError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
