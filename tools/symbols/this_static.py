#!/usr/bin/env python3
"""Decide whether class methods without `this` are members or static.

Itanium mangling does not mark static methods, so the demangler leaves every
non-const method without `this`. A member receives `this` in r0 and its integer
parameters one register later than a static method with the same parameters would
(AAPCS, hard float: float and double parameters go to VFP registers and do not move).
ExportMethodInputs.java lists the core registers and stack words each function reads
before writing them; a read that only the member layout explains is the evidence:

    python3 tools/symbols/this_static.py \\
        --inputs baserom/work/symbols/method_inputs_mhgu.tsv \\
        --controls baserom/work/symbols/method_controls_mhgu.tsv \\
        -o baserom/work/symbols/this_static_mhgu.tsv

Decisions, in order:
- by name: constructors, destructors and `MyDTI::newInstance` (an MtDTI virtual) are
  members; class `operator new` / `operator delete` are static.
- by registers, from the demangled parameter types: `member` when the function uses
  (directly, or as an argument of a call whose prototype is set) a register or stack
  word that only the member layout holds and none that only the static layout holds;
  `static` the other way round, which happens only where a 64-bit parameter's
  alignment differs between the two layouts.
- everything else stays as it is, with a reason: `no evidence` (every read fits both
  layouts, e.g. a member that never touches `this`), `fits static` (every static
  register is read, nothing more: static unless the member's last parameter is
  unused), `by-value type` (a class or enum parameter whose register use is unknown),
  `variadic`, `outside both` (a read neither layout explains: an sret return, or a
  wrong prototype elsewhere), `conflict`.

With --controls (ExportMethodInputs.java `controls`), it also runs the register rule
on const methods (known members) and free functions (which pass arguments as static
methods do) and prints the outcome per kind: the error rate of the `member` decision.

Writes rows for ImportVirtualNames.java: status `named` for members (it adds `this`;
`signature` carries the demangled parameter list with an empty return type), other
decisions with status `static` or `unknown` and a reason, for the record. Output is
derived from the game: write it under baserom/work/.
"""

from __future__ import annotations

import argparse
import collections
import csv
import pathlib
import re
import subprocess
import sys

COLUMNS = ["addr", "class", "method", "slot", "source", "signature", "status", "vtables", "reason"]

CORE = {"bool", "char", "signed char", "unsigned char", "short", "unsigned short", "int", "unsigned int",
        "long", "unsigned long", "wchar_t", "char16_t", "char32_t", "decltype(nullptr)", "std::nullptr_t"}
PAIR = {"long long", "unsigned long long", "__int128"}
VFP = {"float", "double", "long double"}

# Ghidra spellings for ImportVirtualNames.java's type parser.
GHIDRA_TYPES = {"unsigned int": "uint", "unsigned char": "uchar", "unsigned short": "ushort",
                "unsigned long": "uint", "long": "int", "long long": "longlong",
                "unsigned long long": "ulonglong", "signed char": "char", "long double": "double"}


def read_tsv(path: pathlib.Path) -> list[dict]:
    csv.field_size_limit(1 << 30)
    with open(path, newline="") as f:
        return list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))


def demangle(syms: list[str]) -> dict[str, str]:
    if not syms:
        return {}
    out = subprocess.run(["c++filt"], input="\n".join(syms), capture_output=True, text=True, check=True).stdout
    return dict(zip(syms, out.split("\n")))


def split_top(s: str, sep: str = ",") -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch in "<([":
            depth += 1
        elif ch in ">)]":
            depth -= 1
        if ch == sep and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def param_list(demangled: str) -> list[str] | None:
    """The parameter types of a demangled function name, or None if unparsable."""
    s = re.sub(r"(\s+(const|volatile|&|&&))+$", "", demangled.strip())
    if not s.endswith(")"):
        return None
    depth = 0
    for i in range(len(s) - 1, -1, -1):
        if s[i] == ")":
            depth += 1
        elif s[i] == "(":
            depth -= 1
            if depth == 0:
                inner = s[i + 1:-1].strip()
                return [] if inner in ("", "void") else split_top(inner)
    return None


def type_class(t: str) -> str:
    """core (one core register), pair (two, even-aligned), vfp, varargs or value."""
    t = re.sub(r"\bconst\b|\bvolatile\b", "", t).strip()
    t = re.sub(r"\s+", " ", t)
    if t == "...":
        return "varargs"
    if t.endswith(("*", "&")) or "(*)" in t or "(&)" in t or "::*" in t:
        return "core"
    if t in CORE:
        return "core"
    if t in PAIR:
        return "pair"
    if t in VFP:
        return "vfp"
    return "value"


def layout(classes: list[str]) -> set[str]:
    """Core registers (`r0`..`r3`) and stack words (`stack+N`) the parameters occupy."""
    used, ncrn, nsaa = set(), 0, 0
    for c in classes:
        if c == "core":
            if ncrn < 4:
                used.add(f"r{ncrn}")
                ncrn += 1
            else:
                used.add(f"stack+{nsaa}")
                nsaa += 4
        elif c == "pair":
            ncrn += ncrn % 2
            if ncrn <= 2:
                used |= {f"r{ncrn}", f"r{ncrn + 1}"}
                ncrn += 2
            else:
                ncrn = 4
                nsaa += nsaa % 8
                used |= {f"stack+{nsaa}", f"stack+{nsaa + 4}"}
                nsaa += 8
    return used


def parse_inputs(text: str) -> dict[str, str]:
    out = {}
    for item in filter(None, text.split(",")):
        name, _, use = item.rpartition(":")
        out[name] = use
    return out


def by_registers(params: list[str], inputs: dict[str, str]) -> tuple[str, str]:
    """(decision, reason) from the parameter types and the registers read."""
    classes = [type_class(p) for p in params]
    if "varargs" in classes:
        return "unknown", "variadic"
    if "value" in classes:
        return "unknown", "by-value type"
    static, member = layout(classes), layout(["core"] + classes)
    core = {k for k in inputs if k.startswith(("r", "stack+"))}
    strong = {k for k in core if inputs[k] in ("d", "c")}
    only_member = strong & (member - static)
    only_static = strong & (static - member)
    outside = {k for k in strong if k not in static | member}
    if outside:
        return "unknown", "outside both: " + ",".join(sorted(outside))
    if only_member and not only_static:
        return "member", "reads " + ",".join(sorted(only_member))
    if only_static and not only_member:
        return "static", "reads " + ",".join(sorted(only_static))
    if only_member and only_static:
        return "unknown", "conflict"
    if static and static <= strong:
        return "unknown", "fits static"
    return "unknown", "no evidence"


def by_name(row: dict, demangled: str) -> tuple[str, str] | None:
    parts = row["name"].split("::")
    method, cls = parts[-1], parts[-2] if len(parts) > 1 else ""
    mangled = row["mangled"]
    if method.startswith("func_") and method[5:] == row["entry"].rjust(8, "0"):
        return "member", "vtable slot"
    if method == "newInstance" and cls == "MyDTI":
        return "member", "MtDTI virtual"
    if method == cls.split("<")[0] or re.search(r"C[123]E", mangled):
        return "member", "constructor"
    if method.startswith("~") or re.search(r"D[012]E", mangled):
        return "member", "destructor"
    if re.match(r"operator_?(new|delete)", method) or re.search(r"::operator (new|delete)", demangled):
        return "static", "operator new/delete"
    if mangled.startswith("_ZNK"):
        return "member", "const method"
    return None


def ghidra_type(t: str) -> str:
    t = re.sub(r"\s+", " ", t.strip())
    base = re.sub(r"\bconst\b", "", t).replace("&", "*").strip()
    core = re.sub(r"\s+", " ", base.rstrip("* ")).strip()
    return GHIDRA_TYPES.get(core, core) + (" " + "*" * base.count("*") if "*" in base else "")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--inputs", type=pathlib.Path, required=True, help="ExportMethodInputs.java output")
    ap.add_argument("--controls", type=pathlib.Path, help="ExportMethodInputs.java `controls` output")
    ap.add_argument("-o", "--output", type=pathlib.Path, required=True)
    a = ap.parse_args()

    if a.controls:
        ctl = read_tsv(a.controls)
        dem = demangle(sorted({r["mangled"] for r in ctl}))
        result = collections.defaultdict(collections.Counter)
        for r in ctl:
            params = param_list(dem[r["mangled"]])
            if params is None:
                continue
            decision, reason = by_registers(params, parse_inputs(r["inputs"]))
            result[r["kind"]][decision if decision != "unknown" else reason.split(":")[0]] += 1
        for kind, c in sorted(result.items()):
            print(f"controls {kind} ({sum(c.values())}): {dict(c.most_common())}")

    rows = read_tsv(a.inputs)
    dem = demangle(sorted({r["mangled"] for r in rows if r["mangled"]}))
    out, tally = [], collections.Counter()
    for r in rows:
        d = dem.get(r["mangled"], "")
        params = param_list(d) if d else None
        decided = by_name(r, d)
        if decided is None:
            decided = by_registers(params, parse_inputs(r["inputs"])) if params is not None \
                else ("unknown", "no mangled name")
        decision, reason = decided
        tally[(decision, reason.split(":")[0].split(" r")[0])] += 1
        cls, _, method = r["name"].rpartition("::")
        sig = ""
        if params is not None and decision == "member":
            sig = " (" + ", ".join(ghidra_type(p) for p in params) + ")"
        out.append({"addr": r["entry"].rjust(8, "0"), "class": cls, "method": method, "slot": "", "source": "",
                    "signature": sig, "status": "named" if decision == "member" else decision,
                    "vtables": "", "reason": reason})
    a.output.parent.mkdir(parents=True, exist_ok=True)
    with open(a.output, "w", newline="") as f:
        w = csv.DictWriter(f, COLUMNS, delimiter="\t", quoting=csv.QUOTE_NONE, lineterminator="\n", escapechar="\\")
        w.writeheader()
        w.writerows(out)
    for (decision, reason), n in sorted(tally.items(), key=lambda x: -x[1]):
        print(f"{decision:8} {reason:22} {n}")
    print(f"{len(out)} methods -> {a.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
