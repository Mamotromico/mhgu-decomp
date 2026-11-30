#!/usr/bin/env python3
"""Merge carried names into a symbol table, for the next hop of the pipeline.

Reads a symbol table in `nso_dynsym.py` format and the output directories of
`callgraph_match.py` (names.tsv, data.tsv) or `join_dti.py` (names.tsv), and writes
the table with every carried name added as a defined global symbol. The result is a
symbol table in the same format, so it can be the donor of the next hop:

    python3 tools/symbols/merge_names.py baserom/work/symbols/mhxx_1.0_dynsym.tsv \\
        baserom/work/symbols/cg_3ds_linked_mhxx \\
        -o baserom/work/symbols/mhxx_merged.tsv

Only names with status `new` are added (a name the table already has wins), and an
address already named in the table is never renamed. Output is derived from the
game: write it under baserom/work/.
"""

from __future__ import annotations

import argparse
import csv
import pathlib
import shutil
import subprocess
import sys

COLUMNS = ["addr", "size", "type", "bind", "defined", "name", "demangled"]


def read_tsv(path: pathlib.Path) -> list[dict]:
    csv.field_size_limit(1 << 30)
    with open(path, newline="") as f:
        return list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))


def demangle(names: list[str]) -> list[str]:
    if not names or not shutil.which("c++filt"):
        return names
    out = subprocess.run(["c++filt"], input="\n".join(names), capture_output=True,
                         text=True, check=True).stdout.splitlines()
    return out if len(out) == len(names) else names


def carried(directory: pathlib.Path) -> list[tuple[int, str, str, str]]:
    """(address, type, mangled, demangled) of the new names in a matcher output."""
    rows = []
    names = directory / "names.tsv"
    if names.exists():
        for r in read_tsv(names):
            if r.get("status") == "new" and r.get("addr"):
                rows.append((int(r["addr"], 16), "func", r["name"], r.get("demangled") or r["name"]))
    data = directory / "data.tsv"
    if data.exists():
        found = [(int(r["target"], 16), r["donor_name"]) for r in read_tsv(data)
                 if r.get("donor_name") and not r.get("target_name")]
        for (addr, name), dem in zip(found, demangle([n for _, n in found])):
            rows.append((addr, "object", name, dem))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("symbols", type=pathlib.Path, help="nso_dynsym.py table")
    ap.add_argument("carried", type=pathlib.Path, nargs="+", help="matcher output directories")
    ap.add_argument("-o", "--output", type=pathlib.Path, required=True)
    a = ap.parse_args()

    table = read_tsv(a.symbols)
    taken_addr = {int(r["addr"], 16) & ~1 for r in table if r.get("addr") and r.get("defined") == "1"}
    taken_name = {r["name"] for r in table if r.get("defined") == "1"}
    added = skipped = 0
    for d in a.carried:
        for addr, kind, name, dem in carried(d):
            if addr in taken_addr or name in taken_name:
                skipped += 1
                continue
            table.append(dict(addr=f"{addr:08x}", size="0", type=kind, bind="global",
                              defined="1", name=name, demangled=dem))
            taken_addr.add(addr)
            taken_name.add(name)
            added += 1
    a.output.parent.mkdir(parents=True, exist_ok=True)
    with open(a.output, "w", newline="") as f:
        w = csv.DictWriter(f, COLUMNS, delimiter="\t", quoting=csv.QUOTE_NONE,
                           escapechar="\\", extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(table)
    print(f"{added} names added, {skipped} skipped -> {a.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
