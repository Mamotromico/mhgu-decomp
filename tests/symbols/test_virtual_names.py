"""Tests for the virtual name propagation.

    python3 tests/symbols/test_virtual_names.py
"""

from __future__ import annotations

import csv
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "symbols"))

import virtual_names  # noqa: E402


def write(path: Path, head: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, head, delimiter="\t", lineterminator="\n", restval="")
        w.writeheader()
        w.writerows(rows)


class ParseTests(unittest.TestCase):
    def test_parse(self):
        p = virtual_names.parse_demangled
        self.assertEqual(p("nA::cB::move(int, float) const"), ("nA::cB", "move", "(int, float) const"))
        self.assertEqual(p("cX<int (*)(int)>::operator()(int)"), ("cX<int (*)(int)>", "operator()", "(int)"))
        self.assertEqual(p("cX::~cX()"), ("cX", "~cX", "()"))
        self.assertIsNone(p("freeFunction(int)"))
        self.assertIsNone(p("cX::DTI"))


class PropagationTests(unittest.TestCase):
    def test_propagation(self):
        # MtObject (slots 0-5) <- A (adds slot 6) <- B (overrides 6) <- C (inherits B's 6)
        #                          A <- D, A <- E: D and E share one body in slot 6 (folded)
        #                          A <- F: F's slot 6 is named like an unrelated class (ignored)
        dti = [dict(dti="m", name="MtObject", parent_dti=""), dict(dti="a", name="A", parent_dti="m"),
               dict(dti="b", name="B", parent_dti="a"), dict(dti="c", name="C", parent_dti="b"),
               dict(dti="d", name="D", parent_dti="a"), dict(dti="e", name="E", parent_dti="a"),
               dict(dti="f", name="F", parent_dti="a")]
        base = {0: 0x100, 1: 0x104, 2: 0x108, 3: 0x10c, 4: 0x110, 5: 0x114}
        own = {"m": {}, "a": {5: 0x214, 6: 0x200}, "b": {5: 0x314, 6: 0x300}, "c": {5: 0x414, 6: 0x300},
               "d": {6: 0x500}, "e": {6: 0x500}, "f": {6: 0x600}}
        vt = []
        for d, extra in own.items():
            ss = dict(base) | extra
            if d == "m":
                ss = base
            vt += [dict(dti=d, slot=s, target=f"{t:x}") for s, t in ss.items()]
        syms = [dict(addr="200", type="func", demangled="nX::A::move(int)"),
                dict(addr="600", type="func", demangled="Other::move(int)"),
                dict(addr="108", type="func", demangled="MtObject::createUI(MtProperty&)")]
        classes = [dict(dti=r["dti"], qname=("nX::" if r["name"] != "MtObject" else "") + r["name"]) for r in dti]
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            write(t / "dti" / "dti.tsv", ["dti", "name", "parent_dti"], dti)
            write(t / "dti" / "dti_vtables.tsv", ["dti", "slot", "target"], vt)
            write(t / "syms.tsv", ["addr", "type", "demangled"], syms)
            write(t / "classes.tsv", ["dti", "qname"], classes)
            sys.argv = ["virtual_names.py", "--dti", str(t / "dti"), "--symbols", str(t / "syms.tsv"),
                        "--classes", str(t / "classes.tsv"), "-o", str(t / "out.tsv")]
            virtual_names.main()
            rows = {r["addr"]: r for r in virtual_names.read_tsv(t / "out.tsv")}
        got = lambda a: (rows[a]["class"], rows[a]["method"], rows[a]["status"])
        self.assertEqual(got("00000300"), ("nX::B", "move", "ok"))         # owner is B, not C
        self.assertEqual(rows["00000300"]["source"], "00000200")
        self.assertEqual(got("00000500"), ("", "move", "folded"))
        self.assertEqual(got("00000314"), ("nX::B", "getDTI", "ok"))       # seed
        self.assertEqual(rows["00000314"]["signature"], "MtDTI * () const")
        self.assertEqual(got("00000100"), ("MtObject", "~MtObject", "ok"))
        self.assertEqual(rows["00000200"]["status"], "named")
        self.assertEqual(rows["00000600"]["status"], "named")              # kept, not evidence
        self.assertNotIn("00000108", {a for a, r in rows.items() if r["status"] != "named"})


if __name__ == "__main__":
    unittest.main()
