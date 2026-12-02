"""Tests for reading the reference executable.

    python3 tests/ledger/test_refimage.py
"""

from __future__ import annotations

import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "ledger"))

from refimage import BASE_ADDR, body_of, function_extent, is_veneer, literal_pool_targets  # noqa: E402


def word(value: int) -> bytes:
    return struct.pack("<I", value)


class BodyOfTests(unittest.TestCase):
    def test_slices_at_the_offset(self):
        text = b"AAAABBBB"
        self.assertEqual(body_of(text, f"{BASE_ADDR + 4:08x}", 4), b"BBBB")

    def test_out_of_range_is_none(self):
        self.assertIsNone(body_of(b"AAAA", f"{BASE_ADDR + 4:08x}", 4))
        self.assertIsNone(body_of(b"AAAA", "not-hex", 4))

    def test_non_positive_size_is_none(self):
        self.assertIsNone(body_of(b"AAAA", f"{BASE_ADDR:08x}", 0))


class LiteralPoolTargetTests(unittest.TestCase):
    def test_ldr_from_pc_positive_and_negative(self):
        self.assertEqual(literal_pool_targets(word(0xE59F0010)), [(0, 0x18)])
        self.assertEqual(literal_pool_targets(word(0xE51F0010)), [(0, -8)])

    def test_adr_register_load_and_mov_are_not_pool_loads(self):
        for w in (0xE28F0004, 0xE5910004, 0xE1A00000):
            self.assertEqual(literal_pool_targets(word(w)), [])


class FunctionExtentTests(unittest.TestCase):
    def test_leaf_uses_its_instruction_extent_not_the_partition(self):
        self.assertEqual(function_extent(word(0xE12FFF1E), 1368), 4)

    def test_pool_extent_includes_alignment_padding_and_word(self):
        instructions = word(0xE59F0004) + word(0xE12FFF1E)
        self.assertEqual(function_extent(instructions, 16), 16)

    def test_multiple_pool_references_use_the_furthest_word(self):
        instructions = (word(0xE59F0018) + word(0xE59F1004)
                        + word(0xE12FFF1E))
        self.assertEqual(function_extent(instructions, 40), 36)

    def test_interior_backward_pool_reference_does_not_extend_body(self):
        instructions = (word(0xE1A00000) + word(0xE1A00000)
                        + word(0xE51F0010))
        self.assertEqual(function_extent(instructions, 20), 12)

    def test_missing_or_malformed_instruction_extent_fails_closed(self):
        for body, partition in ((None, 4), (b"", 4), (b"abc", 4),
                                (word(0xE12FFF1E) * 2, 4)):
            with self.subTest(body=body, partition=partition):
                with self.assertRaises(ValueError):
                    function_extent(body, partition)

    def test_negative_pool_target_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "literal load"):
            function_extent(word(0xE51F0010), 16)

    def test_unaligned_pool_target_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "literal load"):
            function_extent(word(0xE59F0002), 16)

    def test_pool_word_outside_partition_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "literal load"):
            function_extent(word(0xE59F0010), 24)


class IsVeneerTests(unittest.TestCase):
    def test_the_documented_stub_is_a_veneer(self):
        self.assertTrue(is_veneer(word(0xE28FC604) + word(0xE28CCA47) + word(0xE5BCF05C)))

    def test_the_varying_parts_of_the_stub_are_free(self):
        # A different page delta and GOT slot still decode as a veneer.
        self.assertTrue(is_veneer(word(0xE28FC604) + word(0xE28CCA46) + word(0xE5BCFD64)))

    def test_a_near_miss_encoding_is_not_a_veneer(self):
        # `ldr pc,[r12,#imm]` without writeback is an ordinary jump, not a veneer.
        self.assertFalse(is_veneer(word(0xE28FC604) + word(0xE28CCA47) + word(0xE59CF05C)))

    def test_a_short_body_is_not_a_veneer(self):
        self.assertFalse(is_veneer(word(0xE28FC604) + word(0xE28CCA47)))
        self.assertFalse(is_veneer(None))


if __name__ == "__main__":
    unittest.main()
