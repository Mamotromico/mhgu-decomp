#!/usr/bin/env python3
"""Name and attribute virtual functions from all exported vtables, DTI class or not.

The DTI gives class trees only for reflected classes; the 2,600 other classes with an
exported vtable (`_ZTV`) have none. The trees are not needed: when two vtables hold
the same function in slot m, both inherited slots 0..m from a common base (vtables
grow by appending), so each of those slots is the same method in both. Linking every
such pair groups the (vtable, slot) positions into methods. Bodies of 8 bytes or less
and `__cxa_pure_virtual` are not used as links, since identical tiny bodies are folded
across unrelated classes.

Class names are written as Ghidra's demangler spells them (no spaces).

Destructors of classes without a DTI have no exported names; slots 0 and 1 of such a
vtable are taken as the complete and deleting destructors when slot 1 calls
`operator delete` directly (a deleting destructor's tail; `delete this` anywhere else
goes through the vtable) or slot 0 or 1 stores the class's own vtable pointer (26 of
116,276 other slots reference their own vtable). These count as names in their groups.

A group whose named members agree on one method name names its unnamed members. The
function's class is the vtable that holds it, or the shortest of several (the base
the others inherit it from); a tie leaves the class unknown. A function with a class
but no method name is attributed only (status `class`, placeholder `func_<addr>`).
Functions in DTI class vtables are left to virtual_names.py.

    python3 tools/symbols/vtable_names.py --ztv baserom/work/symbols/ztv_mhgu.tsv \\
        --dti baserom/work/dti_mhgu --classes baserom/work/symbols/classes_mhgu.tsv \\
        --funcs baserom/work/callgraph/mhgu/funcs.tsv \\
        -o baserom/work/symbols/vtable_names_mhgu.tsv

`--ztv` is the exported vtables' slots as dumped from the Ghidra project after the
earlier imports (vtable, sym, slot, target, name). Writes one row per unnamed target:
    addr  class  method  slot  source  status  vtables
status is `ok` (class and method), `class` (class only), `owner?` (method known, the
class ambiguous) or `conflict` (the group's names disagree). `source` is a named
member of the group, whose signature the importer copies. Also prints the hold-out
accuracy. Output is derived from the game: write it under baserom/work/.
"""

from __future__ import annotations

import argparse
import collections
import csv
import pathlib
import subprocess
import sys

COLUMNS = ["addr", "class", "method", "slot", "source", "signature", "status", "vtables"]
TRIVIAL = 8


def read_tsv(path: pathlib.Path) -> list[dict]:
    with open(path, newline="") as f:
        return list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))


def split_qualified(q: str) -> list[str]:
    out, depth, start, i = [], 0, 0, 0
    while i < len(q):
        c = q[i]
        if c in "<(":
            depth += 1
        elif c in ">)":
            depth -= 1
        elif depth == 0 and q.startswith("::", i):
            out.append(q[start:i])
            start = i + 2
            i += 1
        i += 1
    out.append(q[start:])
    return out


def method_of(name: str) -> str | None:
    """`ns::Class::method` -> `method` (`~` for destructors); None for free functions."""
    parts = split_qualified(name)
    if len(parts) < 2 or not parts[-1] or parts[-1].startswith(("FUN_", "func_", "thunk_")):
        return None
    return "~" if parts[-1].startswith("~") else parts[-1]


class UnionFind:
    def __init__(self):
        self.parent: dict = {}

    def find(self, x):
        p = self.parent.setdefault(x, x)
        while p != x:
            self.parent[x] = self.parent.setdefault(p, p)
            x, p = p, self.parent[p]
        return x

    def union(self, a, b):
        a, b = self.find(a), self.find(b)
        if a != b:
            self.parent[a] = b


def ghidra_name(q: str) -> str:
    """The demangled name as Ghidra's demangler spells it (`a<b, unsigned int>` -> `a<b,unsigned_int>`)."""
    q = q.replace(", ", ",")
    while "> >" in q:
        q = q.replace("> >", ">>")
    return q.replace(" ", "_")


def demangle(syms: list[str]) -> dict[str, str]:
    out = subprocess.run(["c++filt"], input="\n".join(syms), capture_output=True, text=True, check=True).stdout
    return {s: ghidra_name(d.removeprefix("vtable for ")) for s, d in zip(syms, out.split("\n"))}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ztv", type=pathlib.Path, required=True, help="exported vtable slots")
    ap.add_argument("--dti", type=pathlib.Path, required=True, help="ExportDtiMap.java output")
    ap.add_argument("--classes", type=pathlib.Path, required=True, help="class_table.py output")
    ap.add_argument("--funcs", type=pathlib.Path, required=True, help="ExportCallGraph.java funcs.tsv")
    ap.add_argument("--refs", type=pathlib.Path, help="ExportCallGraph.java refs.tsv (destructor rule)")
    ap.add_argument("--symbols", type=pathlib.Path, help="merge_names.py output (finds operator delete)")
    ap.add_argument("-o", "--output", type=pathlib.Path, required=True)
    a = ap.parse_args()

    size = {int(r["entry"], 16): int(r["size"]) for r in read_tsv(a.funcs)}
    names: dict[int, str] = {}
    slots: dict[str, dict[int, int]] = collections.defaultdict(dict)   # node -> slot -> target
    cls: dict[str, str] = {}
    ztv = read_tsv(a.ztv)
    dem = demangle(sorted({r["sym"] for r in ztv}))
    for r in ztv:
        node = f"{int(r['vtable'], 16) + 8:08x}"   # the address point, as in the class table
        t = int(r["target"], 16)
        slots[node][int(r["slot"])] = t
        cls[node] = dem[r["sym"]]
        if r["name"]:
            names[t] = r["name"]
    # DTI class vtables without an exported symbol take part as evidence too.
    dti_node = {}
    for r in read_tsv(a.classes):
        if r["vtable"]:
            dti_node[r["dti"]] = r["vtable"]
            cls.setdefault(r["vtable"], r["qname"])
    for r in read_tsv(a.dti / "dti_vtables.tsv"):
        node = dti_node.get(r["dti"])
        if node:
            slots[node].setdefault(int(r["slot"]), int(r["target"], 16) & ~1)
            if r["target_sym"] and not r["target_sym"].startswith(("FUN_", "thunk_FUN_")):
                names.setdefault(int(r["target"], 16) & ~1, r["target_sym"])
    dti_targets = {t for n in dti_node.values() for t in slots.get(n, {}).values()}

    # Destructor rule for vtables without a DTI.
    dtor_pos: set[tuple[str, int]] = set()
    if a.refs and a.symbols:
        csv.field_size_limit(1 << 30)
        thunk = {int(r["entry"], 16): int(r["thunk"], 16) for r in read_tsv(a.funcs) if r["thunk"]}
        delete = {int(r["addr"], 16) & ~1 for r in read_tsv(a.symbols) if r["name"] == "_ZdlPv" and r["addr"]}
        calls: dict[int, set[int]] = collections.defaultdict(set)
        drefs: dict[int, set[int]] = collections.defaultdict(set)
        for r in read_tsv(a.refs):
            if r["target"]:
                t = int(r["target"], 16)
                if r["kind"] in ("call", "tail"):
                    calls[int(r["entry"], 16)].add(thunk.get(t, t))
                elif r["kind"] == "data":
                    drefs[int(r["entry"], 16)].add(t)
        dti_nodes = set(dti_node.values())
        for n, ss in slots.items():
            if n in dti_nodes or 0 not in ss or 1 not in ss:
                continue
            vt = int(n, 16)
            own = lambda f: bool(drefs.get(thunk.get(f, f), set()) & {vt, vt - 8})
            if calls.get(ss[1], set()) & delete or own(ss[0]) or own(ss[1]):
                dtor_pos |= {(n, 0), (n, 1)}

    def linkable(t: int) -> bool:
        return size.get(t, 0) > TRIVIAL and names.get(t) != "__cxa_pure_virtual"

    # Group positions: a shared function at slot m links slots 0..m of both vtables.
    at: dict[tuple[int, int], list[str]] = collections.defaultdict(list)
    for n, ss in slots.items():
        for s, t in ss.items():
            if linkable(t):
                at[(s, t)].append(n)
    uf = UnionFind()
    for (s, t), ns in at.items():
        first = ns[0]
        for other in ns[1:]:
            for j in range(s + 1):
                if j in slots[first] and j in slots[other]:
                    uf.union((first, j), (other, j))

    groups: dict = collections.defaultdict(list)
    for n, ss in slots.items():
        for s in ss:
            groups[uf.find((n, s))].append((n, s))

    def group_methods(g, exclude=None) -> dict[str, int | None]:
        ms: dict[str, int | None] = {}
        for n, s in groups[g]:
            if (n, s) in dtor_pos:
                ms.setdefault("~", None)
            t = slots[n][s]
            if t == exclude or t not in names:
                continue
            m = method_of(names[t])
            if m:
                ms.setdefault(m, t)
        return ms

    hits = misses = 0
    for g, members in groups.items():
        for t in {slots[n][s] for n, s in members if slots[n][s] in names}:
            m = method_of(names[t])
            if not m:
                continue
            others = group_methods(g, exclude=t)
            if len(others) == 1:
                if m in others:
                    hits += 1
                else:
                    misses += 1

    where: dict[int, list[tuple[str, int]]] = collections.defaultdict(list)
    for n, ss in slots.items():
        for s, t in ss.items():
            where[t].append((n, s))
    out, status = [], collections.Counter()
    for t, pos in sorted(where.items()):
        if t in names or t in dti_targets or names.get(t) == "__cxa_pure_virtual":
            continue
        gs = {uf.find(p) for p in pos}
        ms = {}
        for g in gs:
            ms.update(group_methods(g))
        nodes = {n for n, _ in pos}
        shortest = min(len(slots[n]) for n in nodes)
        owners = {cls[n] for n in nodes if len(slots[n]) == shortest}
        owner = owners.pop() if len(owners) == 1 else ""
        if len(ms) > 1:
            st, method, src = "conflict", "", ""
        elif ms:
            (method, src), = ms.items()
            if method == "~":
                src = None   # a destructor's signature is always void ()
            st = "ok" if owner else "owner?"
        else:
            method, src, st = "", "", "class" if owner else ""
        if not st:
            continue
        if method == "~" and owner:
            method = "~" + split_qualified(owner)[-1].split("<")[0]
        status[st] += 1
        out.append({"addr": f"{t:08x}", "class": owner if st in ("ok", "class") else "", "method": method,
                    "slot": pos[0][1], "source": f"{src:08x}" if src else "",
                    "signature": "void ()" if method.startswith("~") else "", "status": st,
                    "vtables": len(nodes)})
    a.output.parent.mkdir(parents=True, exist_ok=True)
    with open(a.output, "w", newline="") as f:
        w = csv.DictWriter(f, COLUMNS, delimiter="\t", quoting=csv.QUOTE_NONE, lineterminator="\n")
        w.writeheader()
        w.writerows(out)
    print(f"vtables {len(slots)}, method groups {len(groups)}")
    print(f"hold-out: {hits} agree, {misses} disagree")
    print(f"{len(out)} unnamed targets: {dict(status)} -> {a.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
