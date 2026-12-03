"""Tests for function-start collection on a synthetic image (no NSO, no Ghidra).

Run with::

    python3 tests/nso/test_function_starts.py
"""

from __future__ import annotations

import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "nso"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "ledger"))

import function_starts as fs
import gotmap
from gotmap import BASE, Image

TEXT = BASE
RODATA = BASE + 0x800
DATA = BASE + 0x1000
SYMTAB, STRTAB, HASH, REL = 0x1100, 0x1140, 0x1180, 0x1200

# Functions in the fixture, and the only evidence that names each.
ENTRY = TEXT + 0x000    # the module entry: b A; the header runs to TEXT + 0x20
A = TEXT + 0x020        # .ARM.exidx
B = TEXT + 0x040        # bl from A
C = TEXT + 0x060        # R_ARM_RELATIVE; a jump table right after its dispatch
D = TEXT + 0x100        # address computed in A (pool literal + add pc)
I = TEXT + 0x140        # R_ARM_RELATIVE; a pool word between dispatch and table
J = TEXT + 0x1E0        # bl from a case of I's table
E = TEXT + 0x200        # tail branch from a case of C's table
F = TEXT + 0x240        # bl from a case of C's table
G = TEXT + 0x280        # exported in .dynsym
PLT = TEXT + 0x300      # PLT header; the first .ARM.exidx entry covers it
STUB = PLT + 0x14

# Words that decode as `bl` but are data; their targets must never become starts.
POOL_BL_AFTER_B = TEXT + 0x1C0
POOL_BL_IN_I = TEXT + 0x1A0

BX_LR = 0xE12FFF1E


def branch(src: int, dst: int, op: int) -> int:
    return op | (((dst - src - 8) >> 2) & 0xFFFFFF)


def b(src, dst, cond=0xE):
    return branch(src, dst, (cond << 28) | 0x0A000000)


def bl(src, dst):
    return branch(src, dst, 0xEB000000)


def prel31(at: int, target: int) -> int:
    return (target - at) & 0x7FFFFFFF


def fixture() -> Image:
    text = bytearray(0x400)

    def put(addr: int, *words: int) -> None:
        struct.pack_into(f"<{len(words)}I", text, addr - TEXT, *words)

    put(ENTRY, b(ENTRY, A))
    text[4:8] = b"MOD0"
    mod0 = TEXT + 4
    put(TEXT + 8, DATA - mod0)                      # .dynamic
    put(TEXT + 0x14, RODATA - mod0, RODATA + 16 - mod0)  # eh_frame_hdr = .ARM.exidx

    # A: push; bl B; ldr r0, [pc, #8]; add r0, pc, r0 (-> D); bl <PLT stub>; pop; pool.
    put(A, 0xE92D4010, bl(A + 4, B), 0xE59F0008, 0xE08F0000, bl(A + 0x10, STUB),
        0xE8BD8010, D - (A + 0xC + 8), bl(A + 0x1C, B + 0x10))
    # B: bx lr, then a pool word that decodes as bl.
    put(B, BX_LR, bl(B + 4, POOL_BL_AFTER_B))
    # C: cmp r0, #2; bhi default; lsl; add r1, pc, #4; ldr r0, [r0, r1]; add pc, r0, r1
    put(C, 0xE3500002, b(C + 4, C + 0x38, cond=8), 0xE1A00100, 0xE28F1004,
        0xE7900001, 0xE080F001,
        0xC, 0x10, 0x14,                             # table at C + 0x18
        b(C + 0x24, E),                              # case 0: tail call
        BX_LR,                                       # case 1
        0xE3A00000, bl(C + 0x30, F), BX_LR)          # case 2, then default at C + 0x38
    put(C + 0x38, BX_LR)
    put(D, BX_LR)
    # I: same dispatch, but the table (at I + 0x1C) follows one pool word.
    put(I, 0xE3500001, b(I + 4, I + 0x2C, cond=8), 0xE1A00100, 0xE28F1008,
        0xE7900001, 0xE080F001,
        bl(I + 0x18, POOL_BL_IN_I),                  # pool word
        0x8, 0xC,                                    # table
        bl(I + 0x24, J), BX_LR, BX_LR)
    put(J, BX_LR)
    put(E, BX_LR)
    put(F, BX_LR)
    put(G, BX_LR)
    put(PLT, fs.PLT_HEADER_FIRST, 0, 0, 0, 0)
    put(STUB, 0xE28FC000, 0xE28CC000, 0xE5BCFFF4)

    rodata = bytearray(0x20)
    struct.pack_into("<IIII", rodata, 0,
                     prel31(RODATA, PLT), 1, prel31(RODATA + 8, A), 1)

    data = bytearray(0x400)

    def dput(addr: int, blob: bytes) -> None:
        off = addr - (DATA - BASE)
        data[off:off + len(blob)] = blob

    dynamic = [(gotmap.DT_SYMTAB, SYMTAB), (gotmap.DT_STRTAB, STRTAB),
               (gotmap.DT_SYMENT, 16), (gotmap.DT_HASH, HASH),
               (gotmap.DT_REL, REL), (gotmap.DT_RELSZ, 24), (gotmap.DT_RELENT, 8),
               (gotmap.DT_NULL, 0)]
    for i, (tag, value) in enumerate(dynamic):
        struct.pack_into("<iI", data, i * 8, tag, value)
    strings = b"\x00g_export\x00"
    dput(SYMTAB, struct.pack("<IIIBBH", 0, 0, 0, 0, 0, 0)
         + struct.pack("<IIIBBH", 1, G - BASE, 4, 0x12, 0, 1))
    dput(STRTAB, strings)
    dput(HASH, struct.pack("<II", 1, 2))
    # Three R_ARM_RELATIVE words: C, I, and a .rodata address (not a start).
    dput(REL, struct.pack("<IIIIII", 0x1300, gotmap.R_ARM_RELATIVE,
                          0x1304, gotmap.R_ARM_RELATIVE, 0x1308, gotmap.R_ARM_RELATIVE))
    dput(0x1300, struct.pack("<III", C - BASE, I - BASE, RODATA - BASE))
    return Image({"text": (TEXT, bytes(text)), "rodata": (RODATA, bytes(rodata)),
                  "data": (DATA, bytes(data))})


class StaticEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.image = fixture()
        self.text = fs.text_of(self.image)

    def test_plt_starts_at_its_header(self):
        self.assertEqual(self.text.code_end, PLT)

    def test_exidx_skips_the_plt_entry(self):
        self.assertEqual(fs.exidx_starts(self.image, self.text), {A})

    def test_relocations_keep_only_text_targets(self):
        dynamic = gotmap.dynamic_entries(self.image)
        self.assertEqual(fs.relocation_starts(self.image, self.text, dynamic), {C, I})

    def test_exports(self):
        dynamic = gotmap.dynamic_entries(self.image)
        symbols = gotmap.read_symbols(self.image, dynamic)
        self.assertEqual(fs.export_starts(self.text, symbols), {G})


class CollectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.starts, cls.stats = fs.collect(fixture())

    def test_every_start_and_its_evidence(self):
        got = {addr: fs.ordered(kinds) for addr, kinds in self.starts.items()}
        self.assertEqual(got, {
            A: "exidx,entry", B: "bl", C: "reloc", D: "adr",
            I: "reloc", J: "bl", E: "tail", F: "bl", G: "export",
        })

    def test_pool_words_are_never_decoded(self):
        self.assertNotIn(POOL_BL_AFTER_B, self.starts)
        self.assertNotIn(POOL_BL_IN_I, self.starts)

    def test_internal_branches_are_not_starts(self):
        self.assertNotIn(C + 0x38, self.starts)
        self.assertNotIn(I + 0x2C, self.starts)

    def test_the_module_header_is_never_a_start(self):
        self.assertFalse(any(addr < A for addr in self.starts))

    def test_plt_is_never_a_start(self):
        self.assertFalse(any(addr >= PLT for addr in self.starts))

    def test_jump_tables_resolve(self):
        self.assertEqual(self.stats["unresolved_jump_tables"], 0)


class JumpTableTests(unittest.TestCase):
    def test_unbounded_table_reads_plausible_offsets(self):
        # No cmp before the dispatch: offsets are read while they point past the table
        # and inside the function; the following instruction word ends the table.
        words = [0xE28F1004, 0xE7900001, 0xE080F001, 0x8, 0xC, BX_LR, BX_LR]
        blob = struct.pack(f"<{len(words)}I", *words) + bytes(8)
        text = fs.Text(TEXT, blob, TEXT + len(blob))
        walker = fs.Walker(text)
        walker.walk(TEXT, TEXT + len(blob), {TEXT})
        self.assertEqual(walker.unresolved_tables, 0)
        self.assertEqual(walker.pool, {TEXT + 0xC, TEXT + 0x10})


PUSH_R4_LR, POP_R4_LR, POP_R4_PC = 0xE92D4010, 0xE8BD4010, 0xE8BD8010
PUSH_FP_LR, POP_FP_LR = 0xE92D4800, 0xE8BD4800
POPNE_FP_LR = 0x18BD4800
CMP_R0_0, MOV_R0_0, MOV_R0_1, MOV_R1_0, NOP = (0xE3500000, 0xE3A00000, 0xE3A00001,
                                               0xE3A01000, 0xE1A00000)


class EpilogueTailTests(unittest.TestCase):
    """A `b` inside the caller's range, right after an `lr` epilogue."""

    def discover(self, words: dict[int, int], starts: set[int]) -> set[int]:
        size = max(words) + 4
        blob = bytearray(size)
        for off, w in words.items():
            struct.pack_into("<I", blob, off, w)
        text = fs.Text(TEXT, bytes(blob), TEXT + size)
        found = {TEXT + s: {"exidx"} for s in starts}
        fs.discover(text, found)
        return {a - TEXT for a in found}

    def test_tail_call_into_an_unnamed_neighbour(self):
        # K: pop {r4, lr}; b T, and T follows K's own `b`: T is a function.
        words = {0x00: PUSH_R4_LR, 0x04: NOP, 0x08: POP_R4_LR, 0x0C: b(0x0C, 0x10),
                 0x10: PUSH_R4_LR, 0x14: POP_R4_PC}
        self.assertEqual(self.discover(words, {0x00}), {0x00, 0x10})

    def test_conditional_tail_call(self):
        # popne {fp, lr}; bne T: the same condition on both, so the path leaves.
        words = {0x00: PUSH_FP_LR, 0x04: CMP_R0_0, 0x08: POPNE_FP_LR,
                 0x0C: b(0x0C, 0x18, cond=1), 0x10: POP_FP_LR, 0x14: BX_LR,
                 0x18: PUSH_R4_LR, 0x1C: POP_R4_PC}
        self.assertEqual(self.discover(words, {0x00}), {0x00, 0x18})

    def test_shared_ending_reached_by_fall_through_is_internal(self):
        # Both paths pop, one branches to the ending the other falls into.
        words = {0x00: PUSH_FP_LR, 0x04: CMP_R0_0, 0x08: b(0x08, 0x14, cond=0),
                 0x0C: POP_FP_LR, 0x10: b(0x10, 0x1C),
                 0x14: POP_FP_LR, 0x18: MOV_R1_0,
                 0x1C: MOV_R0_0, 0x20: BX_LR}
        self.assertEqual(self.discover(words, {0x00}), {0x00})

    def test_frame_dropped_early_is_not_a_tail_call(self):
        # pop {fp, lr} then bne: the function goes on without a frame. The target
        # follows an unconditional `b`, so only the condition rule rejects it.
        words = {0x00: PUSH_FP_LR, 0x04: CMP_R0_0, 0x08: POP_FP_LR,
                 0x0C: b(0x0C, 0x18, cond=1), 0x10: MOV_R0_0, 0x14: b(0x14, 0x20),
                 0x18: MOV_R0_1, 0x1C: NOP, 0x20: BX_LR}
        self.assertEqual(self.discover(words, {0x00}), {0x00})


class TsvTests(unittest.TestCase):
    def test_round_trip_is_sorted_and_ordered(self):
        starts = {0x60000100: {"bl", "exidx"}, 0x60000020: {"reloc"}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "starts.tsv"
            fs.write_tsv(starts, path)
            self.assertEqual(path.read_text(),
                             "addr\tevidence\n60000020\treloc\n60000100\texidx,bl\n")
            self.assertEqual(fs.read_tsv(path), starts)

    def test_bad_header_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "starts.tsv"
            path.write_text("addr\tkinds\n")
            with self.assertRaises(fs.StartsError):
                fs.read_tsv(path)


if __name__ == "__main__":
    unittest.main()
