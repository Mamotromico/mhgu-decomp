#!/usr/bin/env python3
"""Build the target's class table from its DTI map and a named donor's DTI map.

The target's DTI map (ExportDtiMap.java) holds the DTI name strings, which qualify
nested classes by their outer class but not by namespace. The donor's
`mydti_vtable_sym` column (`Outer::Class::MyDTI::vtable` in MHXX 1.0) gives the fully
qualified name; classes pair by name (name and parent name where a name repeats).

    python3 tools/symbols/class_table.py --donor-dti baserom/work/dti \\
        --target-dti baserom/work/dti_mhgu -o baserom/work/symbols/classes_mhgu.tsv

Writes one row per target DTI, parents before children:
    qname  parent_qname  size  dti  mydti_vtable  vtable  nslots  new_instance  ctor
    init_func  note
Addresses are the target's. Output is derived from the game: write it under
baserom/work/.
"""

from __future__ import annotations

import argparse
import collections
import csv
import pathlib
import sys

MYDTI = "::MyDTI::vtable"
COLUMNS = ["qname", "parent_qname", "size", "dti", "mydti_vtable", "vtable", "nslots",
           "new_instance", "ctor", "init_func", "note"]


def read_tsv(path: pathlib.Path) -> list[dict]:
    with open(path, newline="") as f:
        return list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))


def keyed(rows: list[dict]) -> dict[str, dict]:
    by_dti = {r["dti"]: r for r in rows}
    dup = collections.Counter(r["name"] for r in rows)
    out = {}
    for r in rows:
        parent = by_dti.get(r["parent_dti"], {}).get("name", r["parent_name"])
        out[r["name"] if dup[r["name"]] == 1 else f"{r['name']}|{parent}"] = r
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--donor-dti", type=pathlib.Path, required=True)
    ap.add_argument("--target-dti", type=pathlib.Path, required=True)
    ap.add_argument("-o", "--output", type=pathlib.Path, required=True)
    a = ap.parse_args()

    donor = keyed(read_tsv(a.donor_dti / "dti.tsv"))
    rows = read_tsv(a.target_dti / "dti.tsv")
    target = keyed(rows)
    qname = {}
    unqualified = 0
    for key, r in target.items():
        sym = donor.get(key, {}).get("mydti_vtable_sym", "")
        q = sym[:-len(MYDTI)] if sym.endswith(MYDTI) else ""
        n, qs = r["name"].replace(" ", ""), q.replace(" ", "")
        if q and (qs == n or qs.endswith("::" + n)):
            qname[r["dti"]] = q
        else:
            qname[r["dti"]] = r["name"]
            unqualified += 1

    by_dti = {r["dti"]: r for r in rows}
    depth = {}

    def level(d: str) -> int:
        if d not in depth:
            p = by_dti[d]["parent_dti"]
            depth[d] = level(p) + 1 if p in by_dti and p != d else 0
        return depth[d]

    out = []
    for r in sorted(rows, key=lambda r: (level(r["dti"]), qname[r["dti"]])):
        p = r["parent_dti"]
        out.append(dict(qname=qname[r["dti"]],
                        parent_qname=qname.get(p, r["parent_name"]),
                        size=r["size"], dti=r["dti"], mydti_vtable=r["mydti_vtable"],
                        vtable=r["vtable"], nslots=r["nslots"], new_instance=r["new_instance"],
                        ctor=r["ctor"], init_func=r["init_func"], note=r["note"]))
    a.output.parent.mkdir(parents=True, exist_ok=True)
    with open(a.output, "w", newline="") as f:
        w = csv.DictWriter(f, COLUMNS, delimiter="\t", quoting=csv.QUOTE_NONE, lineterminator="\n")
        w.writeheader()
        w.writerows(out)
    nested = sum("::" in r["qname"] for r in out)
    print(f"{len(out)} classes ({nested} nested, {unqualified} without a donor name) -> {a.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
