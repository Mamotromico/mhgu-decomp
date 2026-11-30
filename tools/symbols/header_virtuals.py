#!/usr/bin/env python3
"""Name virtual functions from a library's C++ headers (vtable order by declaration).

Under the Itanium ABI a class's vtable is its primary base's, with overrides in place,
then its own new virtuals in declaration order; a virtual destructor takes two slots
(complete, deleting). This builds each header class's layout that way and applies it
to the target's vtable of the same class (any template instance), but only when the
slot counts are equal and every slot the target already names agrees on the method:
a version difference that moves slots shows up as a count or name mismatch and the
class is skipped.

    python3 tools/symbols/header_virtuals.py --headers baserom/work/ref/NintendoSDK-NEX \\
        --ztv baserom/work/symbols/ztv_mhgu.tsv \\
        --vtable-names baserom/work/symbols/vtable_names_mhgu.tsv \\
        -o baserom/work/symbols/nex_virtuals_mhgu.tsv

Names only functions vtable_names.py left with a class only, in that same class.
Writes rows in vtable_names.py's format (status `ok`, `signature` from the header) for
ImportVirtualNames.java, and prints per-class results. Output is derived from the game:
write it under baserom/work/.
"""

from __future__ import annotations

import argparse
import collections
import csv
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from vtable_names import COLUMNS, demangle, method_of, read_tsv, split_qualified  # noqa: E402

VIRTUAL = re.compile(
    r"virtual\s+(?P<ret>[^;{}()]*?)\s*(?P<name>~?\w+)\s*\((?P<params>[^()]*(?:\([^()]*\)[^()]*)*)\)"
    r"\s*(?P<const>const)?\s*(?:override)?\s*(?:=\s*0)?\s*(?:;|\{)")
CLASS = re.compile(r"\b(?:class|struct)\s+(\w+)\s*(?::\s*([^{;]+))?\{")


def strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"//[^\n]*", "", text)


def body_end(text: str, start: int) -> int:
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return i
    return len(text)


def param_types(params: str) -> list[str]:
    """Parameter types without names or defaults."""
    out = []
    for p in [p.strip() for p in params.split(",") if p.strip() and p.strip() != "void"]:
        p = p.split("=")[0].strip()
        m = re.match(r"(.*?[\w>*&\s])\s*\b(\w+)$", p)
        if m and not re.search(r"[*&]$|\b(const|unsigned|signed|int|char|long|short|bool|float|double)$", p) \
                and len(p.split()) > 1:
            p = m.group(1).strip()
        out.append(re.sub(r"\s+", " ", p))
    return out


def parse_headers(root: pathlib.Path) -> dict[str, dict]:
    """class name -> {base, virtuals: [(name, ret, [param types], const)]}."""
    classes = {}
    for path in sorted(root.rglob("*.h")):
        text = strip_comments(path.read_text(errors="replace"))
        for m in CLASS.finditer(text):
            end = body_end(text, m.end() - 1)
            body = text[m.end():end]
            # Drop nested class bodies so their virtuals stay theirs.
            for n in reversed(list(CLASS.finditer(body))):
                body = body[:n.start()] + body[body_end(body, n.end() - 1) + 1:]
            bases = [re.sub(r"^(public|protected|private|virtual)\s+", "", b.strip())
                     for b in (m.group(2) or "").split(",") if b.strip()]
            virtuals = [(v["name"], re.sub(r"\s+", " ", v["ret"]).strip(), param_types(v["params"]), bool(v["const"]))
                        for v in VIRTUAL.finditer(" ".join(body.split()))]
            if m.group(1) not in classes or virtuals:
                classes[m.group(1)] = {"bases": [b.split("::")[-1].split("<")[0] for b in bases],
                                       "virtuals": virtuals}
    return classes


def layout(name: str, classes: dict, seen=None) -> list[tuple[str, str]] | None:
    """[(method, signature)] per slot; `~` for the two destructor slots."""
    seen = seen or set()
    if name not in classes or name in seen:
        return None
    seen.add(name)
    c = classes[name]
    slots: list[tuple[str, str]] = []
    for b in c["bases"]:
        if b in classes:
            base = layout(b, classes, seen)
            if base is None:
                return None
            if base:   # the first polymorphic base is the primary one
                slots = list(base)
                break
    keys = [(m, sig.split("(", 1)[1] if m != "~" else "") for m, sig in slots]
    for vname, ret, params, const in c["virtuals"]:
        if vname.startswith("~"):
            if ("~", "") in keys:
                continue
            slots += [("~", "void ()"), ("~", "void ()")]
            keys += [("~", ""), ("~", "")]
            continue
        sig = f"{ret} ({', '.join(params)})" + (" const" if const else "")
        key = (vname, sig.split("(", 1)[1])
        if key in keys:
            continue    # an override keeps its base's slot
        slots.append((vname, sig))
        keys.append(key)
    return slots


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--headers", type=pathlib.Path, required=True, help="header tree (NintendoSDK-NEX)")
    ap.add_argument("--namespace", default="nn::nex", help="namespace of the header classes")
    ap.add_argument("--ztv", type=pathlib.Path, required=True, help="exported vtable slots")
    ap.add_argument("--vtable-names", type=pathlib.Path, required=True, help="vtable_names.py output")
    ap.add_argument("-o", "--output", type=pathlib.Path, required=True)
    a = ap.parse_args()

    classes = parse_headers(a.headers)
    rows = read_tsv(a.ztv)
    dem = demangle(sorted({r["sym"] for r in rows}))
    vts: dict[str, dict[int, tuple[int, str]]] = collections.defaultdict(dict)
    for r in rows:
        vts[dem[r["sym"]]][int(r["slot"])] = (int(r["target"], 16), r["name"])
    known = {int(r["addr"], 16): r for r in read_tsv(a.vtable_names)}

    out, result = [], collections.Counter()
    prefix = a.namespace + "::"
    for cname, ss in sorted(vts.items()):
        if not cname.startswith(prefix):
            continue
        base = split_qualified(cname)[-1].split("<")[0]
        if len(split_qualified(cname)) != len(split_qualified(a.namespace)) + 1 or base not in classes:
            continue
        lay = layout(base, classes)
        if not lay:
            continue
        if len(lay) != len(ss):
            result["slot count differs"] += 1
            print(f"skip {cname}: header {len(lay)} slots, binary {len(ss)}")
            continue
        agree = disagree = 0
        for s, (t, name) in ss.items():
            r = known.get(t)
            have = method_of(name) if name else None
            if r and r["status"] == "ok":
                have = "~" if r["method"].startswith("~") else r["method"]
            if have:
                if have == lay[s][0]:
                    agree += 1
                else:
                    disagree += 1
        if disagree:
            result["names disagree"] += 1
            print(f"skip {cname}: {disagree} named slots disagree, {agree} agree")
            continue
        result["applied"] += 1
        for s, (t, name) in ss.items():
            r = known.get(t)
            if not r or r["status"] != "class" or r["class"] != cname:
                continue
            m, sig = lay[s]
            method = "~" + base if m == "~" else m
            out.append({"addr": f"{t:08x}", "class": cname, "method": method, "slot": s, "source": "",
                        "signature": sig, "status": "ok", "vtables": r["vtables"]})
    a.output.parent.mkdir(parents=True, exist_ok=True)
    with open(a.output, "w", newline="") as f:
        w = csv.DictWriter(f, COLUMNS, delimiter="\t", quoting=csv.QUOTE_NONE, lineterminator="\n")
        w.writeheader()
        w.writerows(out)
    print(f"header classes {len(classes)}; vtables: {dict(result)}; {len(out)} functions named -> {a.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
