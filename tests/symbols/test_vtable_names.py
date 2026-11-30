"""Tests for naming and attributing virtual functions from exported vtables.

    python3 tests/symbols/test_vtable_names.py
"""

from __future__ import annotations

import csv
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "symbols"))

import vtable_names  # noqa: E402


def write(path: Path, head: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, head, delimiter="\t", lineterminator="\n", restval="")
        w.writeheader()
        w.writerows(rows)


class VtableNameTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(vtable_names.ghidra_name("a::B<c, unsigned int, d<e> >"), "a::B<c,unsigned_int,d<e>>")
        self.assertEqual(vtable_names.method_of("ns::A::~A"), "~")
        self.assertIsNone(vtable_names.method_of("FUN_1234"))

    def test_grouping(self):
        # A = [~A, foo, bar]; B derives from A: overrides slots 0 and 1, inherits bar
        # (slot 2), adds slot 3. C and D are unrelated but share a tiny body in slot 1.
        vt = {"_ZTV1A": (0x1000, [0x100, 0x104, 0x108]),
              "_ZTV1B": (0x2000, [0x200, 0x204, 0x108, 0x20c]),
              "_ZTV1C": (0x3000, [0x300, 0x900]),
              "_ZTV1D": (0x4000, [0x400, 0x900])}
        names = {0x100: "A::~A", 0x104: "A::foo", 0x108: "A::bar", 0x300: "C::run"}
        rows = [dict(vtable=f"{base:x}", sym=sym, slot=i, target=f"{t:x}", name=names.get(t, ""))
                for sym, (base, ts) in vt.items() for i, t in enumerate(ts)]
        funcs = [dict(entry=f"{t:x}", size=4 if t == 0x900 else 32) for _, ts in vt.values() for t in ts]
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            write(t / "ztv.tsv", ["vtable", "sym", "slot", "target", "name"], rows)
            write(t / "dti" / "dti_vtables.tsv", ["dti", "slot", "target", "target_sym"], [])
            write(t / "classes.tsv", ["dti", "qname", "vtable"], [])
            write(t / "funcs.tsv", ["entry", "size"], funcs)
            sys.argv = ["vtable_names.py", "--ztv", str(t / "ztv.tsv"), "--dti", str(t / "dti"),
                        "--classes", str(t / "classes.tsv"), "--funcs", str(t / "funcs.tsv"),
                        "-o", str(t / "out.tsv")]
            vtable_names.main()
            out = {r["addr"]: r for r in vtable_names.read_tsv(t / "out.tsv")}
        got = lambda a: (out[a]["class"], out[a]["method"], out[a]["status"])
        self.assertEqual(got("00000200"), ("B", "~B", "ok"))
        self.assertEqual(got("00000204"), ("B", "foo", "ok"))
        self.assertEqual(out["00000204"]["source"], "00000104")
        self.assertEqual(got("0000020c"), ("B", "", "class"))
        self.assertEqual(got("00000400"), ("D", "", "class"))      # tiny shared body is no link
        self.assertNotIn("00000900", out)                           # two equal owners: no class

    def test_destructor_rule(self):
        # E: slot 1 tail-calls operator delete -> destructors. F: no evidence -> class only.
        vt = {"_ZTV1E": (0x1000, [0x100, 0x104, 0x108]), "_ZTV1F": (0x2000, [0x200, 0x204])}
        rows = [dict(vtable=f"{base:x}", sym=sym, slot=i, target=f"{t:x}", name="")
                for sym, (base, ts) in vt.items() for i, t in enumerate(ts)]
        funcs = [dict(entry=f"{t:x}", size=32, thunk="") for _, ts in vt.values() for t in ts]
        refs = [dict(entry="104", index=0, kind="tail", target="900", text="")]
        syms = [dict(addr="900", name="_ZdlPv")]
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            write(t / "ztv.tsv", ["vtable", "sym", "slot", "target", "name"], rows)
            write(t / "dti" / "dti_vtables.tsv", ["dti", "slot", "target", "target_sym"], [])
            write(t / "classes.tsv", ["dti", "qname", "vtable"], [])
            write(t / "funcs.tsv", ["entry", "size", "thunk"], funcs)
            write(t / "refs.tsv", ["entry", "index", "kind", "target", "text"], refs)
            write(t / "syms.tsv", ["addr", "name"], syms)
            sys.argv = ["vtable_names.py", "--ztv", str(t / "ztv.tsv"), "--dti", str(t / "dti"),
                        "--classes", str(t / "classes.tsv"), "--funcs", str(t / "funcs.tsv"),
                        "--refs", str(t / "refs.tsv"), "--symbols", str(t / "syms.tsv"), "-o", str(t / "out.tsv")]
            vtable_names.main()
            out = {r["addr"]: r for r in vtable_names.read_tsv(t / "out.tsv")}
        self.assertEqual((out["00000100"]["method"], out["00000100"]["signature"]), ("~E", "void ()"))
        self.assertEqual(out["00000104"]["method"], "~E")
        self.assertEqual(out["00000108"]["status"], "class")
        self.assertEqual(out["00000200"]["status"], "class")


if __name__ == "__main__":
    unittest.main()
