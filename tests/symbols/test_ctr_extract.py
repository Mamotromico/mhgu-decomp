"""Tests for the ExeFS .code decompressor.

    python3 tests/symbols/test_ctr_extract.py
"""

from __future__ import annotations

import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "symbols"))

from ctr_extract import blz_decompress  # noqa: E402


class BlzTests(unittest.TestCase):
    def test_literals_and_backref(self):
        # Stream read backwards from the control byte: three literals, then a
        # 3-byte copy from 3 bytes ahead. The output fills the buffer from the end.
        stream = bytes([0x00, 0x00, ord("a"), ord("b"), ord("c"), 0x10])
        data = stream + struct.pack("<II", (8 << 24) | 14, 0)
        out = blz_decompress(data)
        self.assertEqual(len(out), 14)
        self.assertEqual(out[8:], b"abcabc")

    def test_uncompressed_prefix_kept(self):
        prefix = b"HEAD"
        stream = bytes([ord("x"), 0x00])  # control 0: one literal
        data = prefix + stream + struct.pack("<II", (8 << 24) | 10, 1)
        out = blz_decompress(data)
        self.assertEqual(out[:4], prefix)
        self.assertEqual(out[-1:], b"x")


if __name__ == "__main__":
    unittest.main()
