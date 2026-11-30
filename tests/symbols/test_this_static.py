"""Tests for deciding member or static from parameter registers.

    python3 tests/symbols/test_this_static.py
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "symbols"))

import this_static as ts  # noqa: E402


def decide(params, inputs):
    return ts.by_registers(params, ts.parse_inputs(inputs))[0]


class ParseTests(unittest.TestCase):
    def test_param_list(self):
        self.assertEqual(ts.param_list("A::f(unsigned int, float, B<int, char>*) const"),
                         ["unsigned int", "float", "B<int, char>*"])
        self.assertEqual(ts.param_list("A::f()"), [])
        self.assertEqual(ts.param_list("A::f(void (*)(int), int)"), ["void (*)(int)", "int"])

    def test_layout(self):
        self.assertEqual(ts.layout(["core", "vfp", "core"]), {"r0", "r1"})
        # A 64-bit parameter is even-aligned: after `this` it moves to r2:r3.
        self.assertEqual(ts.layout(["pair"]), {"r0", "r1"})
        self.assertEqual(ts.layout(["core", "pair"]), {"r0", "r2", "r3"})
        self.assertEqual(ts.layout(["core"] * 5), {"r0", "r1", "r2", "r3", "stack+0"})

    def test_ghidra_type(self):
        self.assertEqual(ts.ghidra_type("unsigned int"), "uint")
        self.assertEqual(ts.ghidra_type("MtVector3 const&"), "MtVector3 *")


class DecisionTests(unittest.TestCase):
    def test_extra_register_is_member(self):
        self.assertEqual(decide(["unsigned int"], "r0:d,r1:d"), "member")
        self.assertEqual(decide([], "r0:d"), "member")
        self.assertEqual(decide(["float"], "r0:d,s0:d"), "member")   # floats do not shift

    def test_unlocked_call_is_no_evidence(self):
        self.assertEqual(decide(["unsigned int"], "r0:d,r1:u"), "unknown")
        self.assertEqual(decide(["unsigned int"], "r0:d,r1:c"), "member")

    def test_alignment_hole_is_static(self):
        # static f(long long) reads r1; a member would hold it in r2:r3.
        self.assertEqual(decide(["long long"], "r0:d,r1:d"), "static")

    def test_ambiguous(self):
        self.assertEqual(ts.by_registers(["int"], {"r0": "d"}), ("unknown", "fits static"))
        self.assertEqual(ts.by_registers([], {}), ("unknown", "no evidence"))
        self.assertEqual(ts.by_registers([], {"r0": "d", "r1": "d"})[1], "outside both: r1")
        self.assertEqual(ts.by_registers(["MtVector3"], {"r0": "d"})[1], "by-value type")

    def test_by_name(self):
        row = lambda name, mangled="": {"name": name, "mangled": mangled, "entry": "60001000"}
        self.assertEqual(ts.by_name(row("A::MyDTI::newInstance"), ""), ("member", "MtDTI virtual"))
        self.assertEqual(ts.by_name(row("ns::A::A"), ""), ("member", "constructor"))
        self.assertEqual(ts.by_name(row("A::operator_new", "_ZN1AnwEj"), "A::operator new(unsigned int)"),
                         ("static", "operator new/delete"))
        self.assertEqual(ts.by_name(row("A::func_60001000"), ""), ("member", "vtable slot"))
        self.assertIsNone(ts.by_name(row("A::f", "_ZN1A1fEv"), "A::f()"))


if __name__ == "__main__":
    unittest.main()
