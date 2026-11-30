#!/usr/bin/env python3
"""Turn ExportProperties.java output into a checked field table per class.

Each property row is a field a class declares in its `createProperty()`. Classes
that inherit the function unchanged are skipped. A field belongs to the class whose
own part of the object (past its parent's size) holds its offset: a subclass that
re-declares an ancestor's field is dropped, and one that exposes an ancestor field
the ancestor does not declare moves it there (`declared_by`). A field is kept when
its type has a known size, it lies inside the class and it does not overlap a field
already placed (the class's own fields are placed first).

    python3 tools/symbols/property_fields.py --props baserom/work/props_mhgu \\
        --dti baserom/work/dti_mhgu --classes baserom/work/symbols/classes_mhgu.tsv \\
        -o baserom/work/symbols/fields_mhgu.tsv

Writes one row per field property, ordered by class and offset:
    class  offset  name  type_code  type  size  count  flags  status  declared_by
status is `ok`, or why the field was not placed (`unknown size`, `outside class`,
`overlap`; an alias registered at the same offset shows as an overlap). Accessor properties (no field) are not listed. Output is
derived from the game: write it under baserom/work/.
"""

from __future__ import annotations

import argparse
import collections
import csv
import pathlib
import sys

# MT Framework property type codes: (name, element size in bytes or 0 if unknown).
# Sizes are confirmed by the offset gaps between neighbouring fields. Names follow
# forge's MtType enum (include/Mt/MtProperty.h), which agrees with every code named
# here from the data; codes without a size are not placed yet.
TYPES = {
    1: ("class", 0), 2: ("classref", 4), 3: ("bool", 1), 4: ("u8", 1), 5: ("u16", 2),
    6: ("u32", 4), 7: ("u64", 8), 8: ("s8", 1), 9: ("s16", 2), 10: ("s32", 4),
    11: ("s64", 8), 12: ("f32", 4), 13: ("f64", 8), 14: ("string", 4), 15: ("color", 4),
    16: ("point", 8), 17: ("size", 8), 18: ("rect", 16), 19: ("matrix", 64),
    20: ("vector3", 16), 21: ("vector4", 16), 22: ("quaternion", 16), 24: ("event", 0),
    28: ("event32", 0), 32: ("cstring", 4), 33: ("time", 8), 34: ("float2", 8),
    35: ("float3", 12), 36: ("float4", 16), 40: ("easecurve", 8), 64: ("vector2", 8),
    23: ("property", 0), 25: ("group", 0), 29: ("array", 0), 30: ("propertylist", 0),
    37: ("float3x3", 0), 38: ("float4x3", 0), 39: ("float4x4", 0), 41: ("line", 0),
    42: ("linesegment", 0), 43: ("ray", 0), 44: ("plane", 0), 45: ("sphere", 0),
    46: ("capsule", 0), 47: ("aabb", 0), 48: ("obb", 0), 49: ("cylinder", 0),
    50: ("triangle", 0), 51: ("cone", 0), 52: ("torus", 0), 53: ("ellipsoid", 0),
    54: ("range", 0), 55: ("rangef", 0), 56: ("rangeu16", 0), 57: ("hermitecurve", 0),
    58: ("enumlist", 0), 59: ("float3x4", 0), 60: ("linesegment4", 0), 61: ("aabb4", 0),
    62: ("oscillator", 0), 63: ("variable", 0), 65: ("matrix33", 0), 66: ("rect3dxz", 0),
    67: ("rect3d", 0), 68: ("rect3dcollision", 0), 69: ("planexz", 0), 70: ("rayy", 0),
    71: ("pointf", 0), 72: ("sizef", 0), 73: ("rectf", 0), 74: ("event64", 0),
}
ARRAY = 0x200000
ACCESSOR = 0x800000
COLUMNS = ["class", "offset", "name", "type_code", "type", "size", "count", "flags", "status",
           "declared_by"]


def read_tsv(path: pathlib.Path) -> list[dict]:
    with open(path, newline="") as f:
        return list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--props", type=pathlib.Path, required=True, help="ExportProperties.java output")
    ap.add_argument("--dti", type=pathlib.Path, required=True, help="ExportDtiMap.java output")
    ap.add_argument("--classes", type=pathlib.Path, required=True, help="class_table.py output")
    ap.add_argument("-o", "--output", type=pathlib.Path, required=True)
    a = ap.parse_args()

    dti = {r["dti"]: r for r in read_tsv(a.dti / "dti.tsv")}
    slot4 = {r["dti"]: r["target"] for r in read_tsv(a.dti / "dti_vtables.tsv") if r["slot"] == "4"}
    classes = {r["dti"]: r for r in read_tsv(a.classes)}
    by_name_func = {(r["name"], slot4.get(d, "")): d for d, r in dti.items()}

    def own(d: str, func: str) -> bool:
        """The class's function is its own: no ancestor has the same one."""
        seen = {d}
        p = dti[d]["parent_dti"]
        while p in dti and p not in seen:
            if slot4.get(p) == func:
                return False
            seen.add(p)
            p = dti[p]["parent_dti"]
        return True

    rows = collections.defaultdict(list)
    for r in read_tsv(a.props / "properties.tsv"):
        d = by_name_func.get((r["class"], r["func"]))
        if d is None or not r["offset"] or not own(d, r["func"]):
            continue
        rows[d].append(r)

    def region_owner(d: str, off: int) -> str:
        """The class whose own part of the object (past its parent's size) holds off."""
        seen = set()
        while d in dti and d not in seen:
            seen.add(d)
            p = dti[d]["parent_dti"]
            psize = int(dti[p]["size"], 16) if p in dti and p != d else 0
            if off >= psize:
                return d
            d = p
        return d

    # Own fields first, then fields a subclass declares inside an ancestor's part.
    todo = collections.defaultdict(list)
    for d, props in rows.items():
        for r in props:
            todo[region_owner(d, int(r["offset"], 16))].append((d != region_owner(d, int(r["offset"], 16)), d, r))

    out, status = [], collections.Counter()
    for d, items in todo.items():
        c = classes[d]
        size = int(c["size"], 16)
        placed: list[tuple[int, int]] = []
        names: dict[int, str] = {}
        for promoted, src, r in sorted(items, key=lambda x: (x[0], int(x[2]["offset"], 16), int(x[2]["index"]))):
            off = int(r["offset"], 16)
            code, flags = int(r["type"], 16), int(r["flags"], 16)
            tname, esize = TYPES.get(code, (f"type{code}", 0))
            count = int(r["w5"], 16) if flags & ARRAY and r["w5"] else 1
            total = esize * count
            if promoted and names.get(off) == r["name"]:
                continue  # a subclass repeating this class's own declaration
            if not esize or (flags & ARRAY and not r["w5"]):
                st = "unknown size"
            elif off + total > size:
                st = "outside class"
            elif any(off < e and s < off + total for s, e in placed):
                st = "overlap"
            else:
                st = "ok"
                placed.append((off, off + total))
                names[off] = r["name"]
            status[st] += 1
            out.append(dict({"class": c["qname"]}, offset=f"0x{off:x}", name=r["name"],
                            type_code=code, type=tname, size=esize, count=count,
                            flags=f"0x{flags:x}", status=st,
                            declared_by=classes[src]["qname"] if promoted else ""))
    out.sort(key=lambda r: (r["class"], int(r["offset"], 16)))
    a.output.parent.mkdir(parents=True, exist_ok=True)
    with open(a.output, "w", newline="") as f:
        w = csv.DictWriter(f, COLUMNS, delimiter="\t", quoting=csv.QUOTE_NONE, lineterminator="\n")
        w.writeheader()
        w.writerows(out)
    print(f"{len(out)} field properties in {len(todo)} classes: {dict(status)} -> {a.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
