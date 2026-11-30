#!/usr/bin/env python3
"""Name unnamed virtual functions from the vtable slot they fill.

An override sits in the slot of the method it replaces, so every function in slot s
of any class below the class that introduces s (the topmost ancestor whose vtable has
slot s) is the same method. A known name in such a slot names the slot for the whole
family. A name counts as evidence only when it is qualified by a class of the vtable's
own chain (an identical body folded from an unrelated class does not count).

The function is named in the class that owns its body: the topmost class of the chain
whose slot s holds the same function. Folded bodies fill many slots; a function is
named only when every slot it fills gives the same class and method.

    python3 tools/symbols/virtual_names.py --dti baserom/work/dti_mhgu \\
        --symbols baserom/work/symbols/mhgu_merged.tsv \\
        --classes baserom/work/symbols/classes_mhgu.tsv \\
        -o baserom/work/symbols/virtual_names_mhgu.tsv

Writes one row per unnamed vtable target that some slot names:
    addr  class  method  slot  intro  source  signature  status  slots
status is `ok`, `folded` (one method, several owning classes) or `conflict` (slots
disagree on the method). Targets that already have a name are listed once as `named`
(any vtable target is a virtual method, so the importer gives it `this`). `source` is a named function of the same introduced slot,
whose parameter types the importer copies; for a slot named by SEEDS it is empty and
`signature` holds the seed's return type and parameters. Also prints the hold-out accuracy: each
named target predicted from the other names. Output is derived from the game: write
it under baserom/work/.
"""

from __future__ import annotations

import argparse
import collections
import csv
import pathlib
import sys

# Slots that no exported name covers, named by hand. Each is checked on the binary:
# (class, slot) -> (method, signature for the importer, evidence). The cResource and
# MtStream lists follow forge's MT headers (include/Mt/MtResource.h, MtStream.h,
# MtFileStream.h), whose slot counts match MHGU's (cResource 16, MtStream 23,
# MtFileStream 24).
FORGE_RES = "forge MtResource.h"
FORGE_STREAM = "forge MtStream.h; MtMemoryStream's bodies fit (flag tests, seek on origin 1 / 2)"
SEEDS = {
    ("MtObject", 0): ("~", "void ()", "empty body: the complete destructor"),
    ("MtObject", 1): ("~", "void ()", "frees through the class allocator: the deleting destructor"),
    ("MtObject", 3): ("isEnableInstance", "bool () const", "returns 1 in MtObject"),
    ("MtObject", 5): ("getDTI", "MtDTI * () const", "every override loads its own GOT entry: the class's DTI"),
    ("cResource", 6): ("getUpdateTime", "ulonglong (char *) const", FORGE_RES + "; builds a path on the stack"),
    ("cResource", 7): ("getExtension", "char * () const", FORGE_RES + "; all 359 overrides return an extension"),
    ("cResource", 8): ("compact", "bool (MtStream *)", FORGE_RES),
    ("cResource", 9): ("create", "bool ()", FORGE_RES),
    ("cResource", 10): ("loadEnd", "bool ()", FORGE_RES),
    ("cResource", 11): ("load", "bool (MtStream *)", FORGE_RES),
    ("cResource", 12): ("save", "bool (MtStream *)", FORGE_RES),
    ("cResource", 13): ("convert", "bool (MtStream *)", FORGE_RES + "; calls slot 14 with 0"),
    ("cResource", 14): ("convertEx", "bool (MtStream *, uint)", FORGE_RES),
    ("cResource", 15): ("clear", "void ()", FORGE_RES + "; empty in cResource"),
    ("MtStream", 6): ("isReadable", "bool () const", FORGE_STREAM),
    ("MtStream", 7): ("isWritable", "bool () const", FORGE_STREAM),
    ("MtStream", 8): ("isSeekable", "bool () const", FORGE_STREAM),
    ("MtStream", 9): ("isAsyncReadable", "bool () const", FORGE_STREAM),
    ("MtStream", 10): ("getPosition", "uint () const", FORGE_STREAM),
    ("MtStream", 11): ("close", "void ()", FORGE_STREAM),
    ("MtStream", 12): ("flush", "void ()", FORGE_STREAM),
    ("MtStream", 13): ("read", "uint (void *, uint)", FORGE_STREAM),
    ("MtStream", 14): ("readAsync", "uint (void *, uint)", FORGE_STREAM),
    ("MtStream", 15): ("readAwait", "void ()", FORGE_STREAM),
    ("MtStream", 16): ("isAsyncReading", "bool () const", FORGE_STREAM),
    ("MtStream", 17): ("write", "uint (void *, uint)", FORGE_STREAM),
    ("MtStream", 18): ("setLength", "void (uint)", FORGE_STREAM),
    ("MtStream", 19): ("getLength", "uint () const", FORGE_STREAM),
    ("MtStream", 20): ("seek", "void (int, int)", FORGE_STREAM),
    ("MtStream", 21): ("skip", "void (uint)", FORGE_STREAM),
    ("MtStream", 22): ("isAsyncOperationOk", "bool () const", FORGE_STREAM),
    ("MtFileStream", 23): ("open", "void (MtFile *)", "forge MtFileStream.h"),
}
COLUMNS = ["addr", "class", "method", "slot", "intro", "source", "signature", "status", "slots"]


def read_tsv(path: pathlib.Path) -> list[dict]:
    with open(path, newline="") as f:
        return list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))


def split_qualified(q: str) -> list[str]:
    """Splits on `::` outside template brackets and parentheses."""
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


def parse_demangled(d: str) -> tuple[str, str, str] | None:
    """`A::B::method(int, float) const` -> ("A::B", "method", "(int, float) const")."""
    d = d.strip()
    tail = ""
    for q in (" const", " volatile"):
        if d.endswith(q):
            tail = q + tail
            d = d[: -len(q)]
    if not d.endswith(")"):
        return None
    depth = 0
    for i in range(len(d) - 1, -1, -1):
        if d[i] == ")":
            depth += 1
        elif d[i] == "(":
            depth -= 1
            if depth == 0:
                break
    else:
        return None
    parts = split_qualified(d[:i])
    if len(parts) < 2:
        return None
    return "::".join(parts[:-1]), parts[-1], d[i:] + tail


def norm(q: str) -> str:
    return q.replace(" ", "")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dti", type=pathlib.Path, required=True, help="ExportDtiMap.java output")
    ap.add_argument("--symbols", type=pathlib.Path, required=True, help="merge_names.py output")
    ap.add_argument("--classes", type=pathlib.Path, required=True, help="class_table.py output")
    ap.add_argument("-o", "--output", type=pathlib.Path, required=True)
    a = ap.parse_args()

    dti = {r["dti"]: r for r in read_tsv(a.dti / "dti.tsv")}
    qname = {r["dti"]: r["qname"] for r in read_tsv(a.classes)}
    slots: dict[str, dict[int, int]] = collections.defaultdict(dict)
    for r in read_tsv(a.dti / "dti_vtables.tsv"):
        slots[r["dti"]][int(r["slot"])] = int(r["target"], 16) & ~1
    names: dict[int, tuple[str, str, str]] = {}
    for r in read_tsv(a.symbols):
        if r["addr"] and r["type"] == "func":
            p = parse_demangled(r["demangled"])
            names[int(r["addr"], 16) & ~1] = p if p else ("", "", "")

    def chain(d: str) -> list[str]:
        """d and its ancestors, nearest first."""
        out, seen = [], set()
        while d in dti and d not in seen:
            out.append(d)
            seen.add(d)
            d = dti[d]["parent_dti"]
        return out

    chains = {d: chain(d) for d in slots}

    def intro(d: str, s: int) -> str:
        return [c for c in chains[d] if s in slots.get(c, {})][-1]

    def owner(d: str, s: int, t: int) -> str:
        return [c for c in chains[d] if slots.get(c, {}).get(s) == t][-1]

    # Evidence: (intro, slot) -> {method: {target: example}}
    evidence: dict[tuple[str, int], dict[str, set[int]]] = collections.defaultdict(lambda: collections.defaultdict(set))
    for d, ss in slots.items():
        quals = {norm(qname.get(c, "")) for c in chains[d]}
        for s, t in ss.items():
            n = names.get(t)
            if n and n[1] and norm(n[0]) in quals:
                m = "~" if n[1].startswith("~") else n[1]
                evidence[(intro(d, s), s)][m].add(t)

    seeded = {}
    for d, r in dti.items():
        for s, (m, sig, _) in SEEDS.items():
            if r["name"] == s[0] and s[1] in slots.get(d, {}):
                if set(evidence.get((d, s[1]), {})) - {m}:
                    sys.exit(f"seed {s} also named by symbols: {dict(evidence[(d, s[1])])}")
                seeded[(d, s[1])] = (m, sig)

    def predict(key, exclude=None) -> str | None:
        if key in seeded:
            return seeded[key][0]
        ms = {m for m, ts in evidence.get(key, {}).items() if ts - {exclude}}
        return ms.pop() if len(ms) == 1 else None

    # Hold-out: predict each named target's method from the other targets' names.
    hits = misses = 0
    for d, ss in slots.items():
        for s, t in ss.items():
            n = names.get(t)
            if not n or not n[1]:
                continue
            m = predict((intro(d, s), s), exclude=t)
            if m is None:
                continue
            if m == ("~" if n[1].startswith("~") else n[1]):
                hits += 1
            else:
                misses += 1

    cands: dict[int, set[tuple[str, str]]] = collections.defaultdict(set)
    where: dict[int, list[tuple[str, int]]] = collections.defaultdict(list)
    for d, ss in slots.items():
        for s, t in ss.items():
            if t in names:
                continue
            key = (intro(d, s), s)
            m = predict(key)
            if m is None:
                continue
            o = owner(d, s, t)
            cands[t].add((o, m))
            where[t].append(key)

    out, status = [], collections.Counter()
    for t, cs in cands.items():
        methods = {m for _, m in cs}
        st = "ok" if len(cs) == 1 else "folded" if len(methods) == 1 else "conflict"
        status[st] += 1
        o, m = sorted(cs)[0]
        key = where[t][0]
        if key in seeded:
            src, sig = None, seeded[key][1]
        else:
            src = min(evidence[key][m])
            sig = names[src][2]
        cls = qname.get(o, dti[o]["name"])
        method = "~" + split_qualified(cls)[-1].split("<")[0] if m == "~" else m
        out.append({"addr": f"{t:08x}", "class": cls if st == "ok" else "", "method": method if st != "conflict" else "",
                    "slot": key[1], "intro": qname.get(key[0], dti[key[0]]["name"]), "source": f"{src:08x}" if src is not None else "",
                    "signature": sig, "status": st, "slots": len(where[t])})
    for t in sorted({t for ss in slots.values() for t in ss.values() if t in names and names[t][1]}):
        q, m, sig = names[t]
        out.append({"addr": f"{t:08x}", "class": q, "method": m, "slot": "", "intro": "", "source": "",
                    "signature": sig, "status": "named", "slots": ""})
    out.sort(key=lambda r: r["addr"])
    a.output.parent.mkdir(parents=True, exist_ok=True)
    with open(a.output, "w", newline="") as f:
        w = csv.DictWriter(f, COLUMNS, delimiter="\t", quoting=csv.QUOTE_NONE, lineterminator="\n")
        w.writeheader()
        w.writerows(out)
    named_slots = sum(1 for v in evidence.values() if len(v) == 1)
    conflicting = sum(1 for v in evidence.values() if len(v) > 1)
    print(f"introduced slots named: {named_slots} ({conflicting} conflicting), seeded: {len(seeded)}")
    print(f"hold-out: {hits} agree, {misses} disagree")
    print(f"{len(cands)} unnamed targets: {dict(status)}; {len(out) - len(cands)} named -> {a.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
