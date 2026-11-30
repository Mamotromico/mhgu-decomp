"""Tests for the call-graph matcher's rules on small synthetic builds.

    python3 tests/symbols/test_callgraph_match.py
"""

from __future__ import annotations

import collections
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "symbols"))

from callgraph_match import Build, Matcher, dti_keys, favourite  # noqa: E402


def build(seqs, ninstr=None):
    b = Build.__new__(Build)
    b.seq = collections.defaultdict(list, {a: list(s) for a, s in seqs.items()})
    b.ninstr = ninstr or {a: 10 for a in seqs}
    b.names, b.data_names, b.dti = {}, {}, []
    b.thunk = {}
    return b


def F(a):
    return ("func", a)


class FavouriteTests(unittest.TestCase):
    def test_clear_winner(self):
        self.assertEqual(favourite(collections.Counter({1: 4, 2: 2})), 1)
        self.assertEqual(favourite(collections.Counter({1: 1})), 1)

    def test_tie_is_ambiguous(self):
        self.assertIsNone(favourite(collections.Counter({1: 3, 2: 2})))


class ForwarderTests(unittest.TestCase):
    def test_veneer_chain_collapses(self):
        b = build({1: [F(2)], 2: [F(3)], 3: [], 4: [F(1), ("str", "x")]},
                  {1: 2, 2: 2, 3: 20, 4: 30})
        b.collapse_forwarders()
        self.assertEqual(b.seq[4], [F(3), ("str", "x")])

    def test_thunk_column_collapses(self):
        b = build({1: [], 3: [], 4: [F(1)]}, {1: 1, 3: 20, 4: 30})
        b.thunk = {1: 3}
        b.collapse_forwarders()
        self.assertEqual(b.seq[4], [F(3)])

    def test_large_function_is_not_a_veneer(self):
        b = build({1: [F(3)], 3: [], 4: [F(1)]}, {1: 40, 3: 20, 4: 30})
        b.collapse_forwarders()
        self.assertEqual(b.seq[4], [F(1)])


class RuleTests(unittest.TestCase):
    def matcher(self, d, t):
        m = Matcher(d, t, 4.0, 0.3)
        return m

    def test_align_pairs_gap_between_anchors(self):
        # Donor 10 calls 11, 12, 13; target 20 calls 21, 22, 23. 11~21 and 13~23 known.
        d = build({10: [F(11), F(12), F(13)], 11: [], 12: [], 13: []})
        t = build({20: [F(21), F(22), F(23)], 21: [], 22: [], 23: []})
        m = self.matcher(d, t)
        for a, b in ((10, 20), (11, 21), (13, 23)):
            m.accept(a, b, "seed", 0)
        m.run(5)
        self.assertEqual(m.d2t.get(12), 22)

    def test_unequal_gap_is_not_paired(self):
        d = build({10: [F(11), F(12), F(13)], 11: [], 12: [], 13: []})
        t = build({20: [F(21), F(22), F(24), F(23)], 21: [], 22: [], 23: [], 24: []})
        m = self.matcher(d, t)
        for a, b in ((10, 20), (11, 21), (13, 23)):
            m.accept(a, b, "seed", 0)
        m.run(5)
        self.assertNotIn(12, m.d2t)

    def test_gap_intersects_callers(self):
        # 11 sits between anchors in two callers; each target gap has two unknowns,
        # but only 62 is in both.
        d = build({10: [F(1), F(11), F(2)], 30: [F(3), F(11), F(4)],
                   1: [], 2: [], 3: [], 4: [], 11: []})
        t = build({20: [F(51), F(61), F(62), F(52)], 40: [F(53), F(62), F(63), F(54)],
                   51: [], 52: [], 53: [], 54: [], 61: [], 62: [], 63: []})
        m = self.matcher(d, t)
        for a, b in ((10, 20), (30, 40), (1, 51), (2, 52), (3, 53), (4, 54)):
            m.accept(a, b, "seed", 0)
        m.run(5)
        self.assertEqual(m.d2t.get(11), 62)
        self.assertEqual(m.source[11][0], "gap")

    def test_gap_single_caller_is_ambiguous(self):
        d = build({10: [F(1), F(11), F(2)], 1: [], 2: [], 11: []})
        t = build({20: [F(51), F(61), F(62), F(52)], 51: [], 52: [], 61: [], 62: []})
        m = self.matcher(d, t)
        for a, b in ((10, 20), (1, 51), (2, 52)):
            m.accept(a, b, "seed", 0)
        m.run(5)
        self.assertNotIn(11, m.d2t)

    def test_slot_frequency_guard(self):
        # A function in 2 donor slots never pairs with one folded into 100 target slots.
        d, t = build({1: [], 2: []}), build({7: [], 8: []})
        m = self.matcher(d, t)
        m.dfreq = collections.Counter({1: 2, 2: 2})
        m.tfreq = collections.Counter({7: 100, 8: 3})
        self.assertFalse(m.slot_freq_ok(1, 7))
        self.assertTrue(m.slot_freq_ok(2, 8))

    def test_vtable_segments(self):
        # Root (2 slots both) <- Base (4 donor, 5 target: one slot added) <- Leaf.
        # Cutting at the ancestors' slot counts keeps the leaf's own segment positional.
        def dti(rows):
            return [dict(dti=a, name=n, parent_dti=p, parent_name="", note="", vtable="",
                         mydti_vtable="", new_instance="", ctor="", init_func="")
                    for a, n, p in rows]
        rows = [("r", "Root", ""), ("b", "Base", "r"), ("l", "Leaf", "b")]
        d, t = build({}), build({})
        d.dti, t.dti = dti(rows), dti(rows)
        d.slots = {"r": [F(1), F(2)], "b": [F(1), F(2), F(3), F(4)],
                   "l": [F(1), F(2), F(3), F(4), F(5), F(6)]}
        t.slots = {"r": [F(11), F(12)], "b": [F(11), F(12), F(13), F(19), F(14)],
                   "l": [F(11), F(12), F(13), F(19), F(14), F(15), F(16)]}
        for b in (d, t):
            b.ninstr = {a: 10 for s in b.slots.values() for _, a in s}
        m = self.matcher(d, t)
        dk, tk = dti_keys(d.dti), dti_keys(t.dti)
        segs = m.segments("Leaf", dk, tk)
        self.assertEqual([(len(a), len(b)) for a, b in segs], [(2, 2), (2, 3), (2, 2)])
        for a, b in ((1, 11), (2, 12)):
            m.accept(a, b, "seed", 0)
        votes = []
        for a, b in segs:
            m.vtable_votes(a, b, lambda x, y, s: votes.append((x, y, s)), lambda *z: None)
        self.assertIn((5, 15, "vtseg"), votes)
        self.assertIn((6, 16, "vtseg"), votes)
        self.assertNotIn((4, 19, "vtseg"), votes)

    def test_address_order_gap(self):
        # Anchors 10~110 and 40~140; two functions between them on each side pair in
        # order. The gap 40..60 has one donor and two target functions: left alone.
        d = build({10: [], 20: [], 30: [], 40: [], 50: [], 60: []})
        t = build({110: [], 120: [], 130: [], 140: [], 150: [], 155: [], 160: []})
        m = self.matcher(d, t)
        m.address_order = True
        for a, b in ((10, 110), (40, 140), (60, 160)):
            m.accept(a, b, "seed", 0)
        m.run(5)
        self.assertEqual((m.d2t.get(20), m.d2t.get(30)), (120, 130))
        self.assertEqual(m.source[20][0], "order")
        self.assertNotIn(50, m.d2t)

    def test_address_order_size_mismatch(self):
        d = build({10: [], 20: [], 40: []}, {10: 10, 20: 10, 40: 10})
        t = build({110: [], 120: [], 140: []}, {110: 10, 120: 30, 140: 10})
        m = self.matcher(d, t)
        m.address_order = True
        for a, b in ((10, 110), (40, 140)):
            m.accept(a, b, "seed", 0)
        m.run(5)
        self.assertNotIn(20, m.d2t)

    def test_unique_string(self):
        d = build({1: [("str", "only here")], 2: [("str", "common")], 3: [("str", "common")]})
        t = build({7: [("str", "only here")], 8: [("str", "common")], 9: [("str", "common")]})
        m = self.matcher(d, t)
        m.run(5)
        self.assertEqual(m.d2t, {1: 7})

    def test_size_ratio_rejects(self):
        d = build({1: [("str", "only here")]}, {1: 10})
        t = build({7: [("str", "only here")]}, {7: 100})
        m = self.matcher(d, t)
        m.run(5)
        self.assertEqual(m.d2t, {})

    def test_verify_inconsistent_neighbours(self):
        # 1~7 calls three paired functions; the target's 7 calls none of their partners.
        d = build({1: [F(2), F(3), F(4)], 2: [], 3: [], 4: []})
        t = build({7: [F(9)], 12: [], 13: [], 14: [], 9: []})
        m = self.matcher(d, t)
        for a, b in ((2, 12), (3, 13), (4, 14)):
            m.accept(a, b, "vtable", 0)
        m.accept(1, 7, "unique", 1, 1)
        self.assertEqual(dict(m.verify()), {"neighbours": 1})
        self.assertNotIn(1, m.d2t)
        self.assertEqual(m.d2t[2], 12)   # seeds are never dropped

    def test_verify_weak_size(self):
        # A single unique vote with a 3x size difference and no confirming neighbours
        # is dropped; the same pair confirmed by its neighbours stays.
        d = build({1: [], 5: [F(2), F(3), F(4)], 2: [], 3: [], 4: []}, {1: 10, 5: 10, 2: 10, 3: 10, 4: 10})
        t = build({7: [], 8: [F(12), F(13), F(14)], 12: [], 13: [], 14: []},
                  {7: 30, 8: 30, 12: 10, 13: 10, 14: 10})
        m = self.matcher(d, t)
        for a, b in ((2, 12), (3, 13), (4, 14)):
            m.accept(a, b, "vtable", 0)
        m.accept(1, 7, "unique", 1, 1)
        m.accept(5, 8, "unique", 1, 1)
        self.assertEqual(dict(m.verify()), {"weak size": 1})
        self.assertNotIn(1, m.d2t)
        self.assertEqual(m.d2t[5], 8)


if __name__ == "__main__":
    unittest.main()
