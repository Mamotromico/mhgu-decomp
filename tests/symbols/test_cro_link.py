"""Tests for the CRS/CRO linker on a synthetic static module and one CRO.

    python3 tests/symbols/test_cro_link.py
"""

from __future__ import annotations

import contextlib
import io
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "symbols"))

import cro_link  # noqa: E402

SEG_OFF, NEXP_OFF, NIMP_OFF, EXT_OFF, RELOC_OFF, STR_OFF = 0x200, 0x240, 0x280, 0x2c0, 0x300, 0x340


def make_module(segs, exports, imports, relocs, size=0x1000):
    """segs: [(off, size, type)]; exports: [(name, tag)]; imports: [(name, [(tag, addend)])];
    relocs: [(tag, seg, addend)]."""
    buf = bytearray(size)
    buf[0x80:0x84] = b"CRO0"
    h = dict.fromkeys(cro_link.HEADER_FIELDS[1:], 0)
    strs = bytearray()

    def s(name):
        off = STR_OFF + len(strs)
        strs.extend(name.encode() + b"\0")
        return off

    for i, seg in enumerate(segs):
        struct.pack_into("<3I", buf, SEG_OFF + 12 * i, *seg)
    for i, (name, tag) in enumerate(exports):
        struct.pack_into("<2I", buf, NEXP_OFF + 8 * i, s(name), tag)
    ext = 0
    for i, (name, patches) in enumerate(imports):
        struct.pack_into("<2I", buf, NIMP_OFF + 8 * i, s(name), EXT_OFF + 12 * ext)
        for j, (tag, addend) in enumerate(patches):
            struct.pack_into("<IBBBBI", buf, EXT_OFF + 12 * ext, tag, 2,
                             int(j == len(patches) - 1), 0, 0, addend)
            ext += 1
    for i, (tag, seg, addend) in enumerate(relocs):
        struct.pack_into("<IBBBBI", buf, RELOC_OFF + 12 * i, tag, 2, seg, 0, 0, addend)
    buf[STR_OFF:STR_OFF + len(strs)] = strs
    h.update(seg_off=SEG_OFF, seg_n=len(segs), nexp_off=NEXP_OFF, nexp_n=len(exports),
             nimp_off=NIMP_OFF, nimp_n=len(imports), extpatch_off=EXT_OFF, extpatch_n=ext,
             reloc_off=RELOC_OFF, reloc_n=len(relocs))
    struct.pack_into(f"<{len(h)}I", buf, 0x84, *h.values())
    return bytes(buf)


def tag(off, seg):
    return (off << 4) | seg


class LinkTests(unittest.TestCase):
    def test_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            mods = d / "mods"
            mods.mkdir()
            # Static: text 0x100000, data 0x100100; exports foo, imports bar into data+4.
            (mods / "static.crs").write_bytes(make_module(
                [(0x100000, 0x100, 0), (0x100100, 0x100, 2)],
                [("foo", tag(0x11, 0))], [("bar", [(tag(4, 1), 0)])], []))
            code = d / "code.bin"
            code.write_bytes(bytes(0x200))
            # CRO: text at file 0x600, data at 0x700, bss; exports bar, imports foo twice.
            (mods / "roTest.cro").write_bytes(make_module(
                [(0x600, 0x100, 0), (0x700, 0x40, 2), (0, 0x10, 3)],
                [("bar", tag(0x20, 0))],
                [("foo", [(tag(0, 1), 0), (tag(0x10, 1), 4)])],
                [(tag(8, 1), 0, 0x30), (tag(0xc, 1), 2, 0x20)]))
            out = d / "out"
            with contextlib.redirect_stdout(io.StringIO()):
                sys.argv = ["cro_link", str(mods), str(code), "--base", "0x2000000", "-o", str(out)]
                self.assertEqual(cro_link.main(), 0)

            base = 0x2000000
            linked = (out / "code.bin").read_bytes()
            self.assertEqual(struct.unpack_from("<I", linked, 0x104)[0], base + 0x620)
            cro = (out / "cro.bin").read_bytes()
            data = 0x700
            self.assertEqual(struct.unpack_from("<I", cro, data)[0], 0x100011)
            self.assertEqual(struct.unpack_from("<I", cro, data + 0x10)[0], 0x100015)
            self.assertEqual(struct.unpack_from("<I", cro, data + 8)[0], base + 0x630)
            self.assertEqual(struct.unpack_from("<I", cro, data + 0xc)[0], base + 0x1020)  # .bss + 0x20

            seeds = (out / "seeds.tsv").read_text().split()[1:]
            self.assertEqual(seeds, [f"{base + 0x630:08x}"])  # data -> data is not a seed
            layout = [l.split("\t") for l in (out / "layout.tsv").read_text().splitlines()[1:]]
            self.assertEqual([r[2] for r in layout], ["text", "data", "bss"])
            self.assertEqual(int(layout[2][3], 16), base + 0x1000)  # .bss after the file
            labels = (out / "labels.tsv").read_text()
            self.assertIn(f"{base + 0x620:08x}\tbar\tbar\troTest\ttext", labels)
            self.assertIn("00100011\tfoo\tfoo\tstatic\ttext", labels)


if __name__ == "__main__":
    unittest.main()
