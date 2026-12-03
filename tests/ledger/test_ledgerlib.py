"""Tests for the ledger's schema, reader, writer, block table and progress predicates.

Pure functions and temp files. Run with::

    python3 tests/ledger/test_ledgerlib.py
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "ledger"))

import ledgerlib as L
from ledgerlib import LedgerError


def entry(addr="60000000", kind="function", name=None, name_src="generated", bind="",
          size="4", origin="game", unit="", decompiled="false") -> dict:
    if name is None:
        name = L.placeholder_name(kind, addr) if kind != "external" else "_Zext"
    if kind == "external":
        addr, size = "", ""
    return {"addr": addr, "kind": kind, "name": name, "name_src": name_src, "bind": bind,
            "size": size, "origin": origin, "unit": unit, "decompiled": decompiled}


class SchemaTests(unittest.TestCase):
    def test_columns_follow_the_documented_schema(self):
        self.assertEqual(L.LEDGER_COLUMNS, ["addr", "kind", "name", "name_src", "bind",
                                            "size", "origin", "unit", "decompiled"])

    def test_origins(self):
        for origin in ("game", "mt", "unknown", "nex", "nnsdk", "lib_c2"):
            self.assertTrue(L.is_origin(origin), origin)
        for origin in ("", "NEX", "9lib", "a-b"):
            self.assertFalse(L.is_origin(origin), origin)
        self.assertTrue(L.is_library("curl"))
        self.assertFalse(L.is_library("mt"))
        self.assertFalse(L.is_library("unknown"))

    def test_addresses(self):
        self.assertTrue(L.is_address("6000abcd"))
        self.assertFalse(L.is_address("6000ABCD"))
        self.assertFalse(L.is_address("0x600000"))
        self.assertEqual(L.format_addr(0x60000024), "60000024")

    def test_placeholder_names(self):
        self.assertEqual(L.placeholder_names("function", "60000024"), ("func_60000024",))
        self.assertEqual(L.placeholder_names("vtable", "6172f000"),
                         ("D_6172f000", "s_6172f000"))
        self.assertEqual(L.placeholder_names("external", ""), ())
        with self.assertRaises(LedgerError):
            L.placeholder_name("external", "")


class UnitTests(unittest.TestCase):
    def test_valid_and_invalid_units(self):
        for unit in ("", "nEnemy/", "nEnemy/cEm001", "nEnemy/boss/cEm100"):
            self.assertTrue(L.is_unit(unit), unit)
        for unit in ("/", "nEnemy//cEm001", "/nEnemy", "nEnemy/cEm001.cpp", "../x"):
            self.assertFalse(L.is_unit(unit), unit)

    def test_split_and_translation_units(self):
        self.assertEqual(L.split_unit(""), ("", ""))
        self.assertEqual(L.split_unit("nEnemy/"), ("nEnemy", ""))
        self.assertEqual(L.split_unit("nEnemy/boss/cEm100"), ("nEnemy/boss", "cEm100"))
        self.assertTrue(L.is_translation_unit("nEnemy/cEm001"))
        self.assertFalse(L.is_translation_unit("nEnemy/"))
        self.assertFalse(L.is_translation_unit("cEm001"))


class ReadWriteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "ledger.tsv"

    def tearDown(self):
        self.tmp.cleanup()

    def test_write_is_canonical_and_reads_back(self):
        entries = [entry(kind="external", name="_Zb", name_src="binary", bind="GLOBAL",
                         origin="nnsdk"),
                   entry("60000024"), entry("60000000", name='quote"d'),
                   entry(kind="external", name="_Za", name_src="binary", origin="nnsdk")]
        L.write_entries(self.path, entries)
        got = L.read_entries(self.path)
        self.assertEqual([L.entry_key(e) for e in got],
                         ["60000000", "60000024", "_Za", "_Zb"])
        self.assertEqual(got[0]["name"], 'quote"d')
        self.assertEqual(self.path.read_text().splitlines()[0], "\t".join(L.LEDGER_COLUMNS))

    def test_fields_with_tabs_are_refused(self):
        with self.assertRaises(LedgerError):
            L.write_entries(self.path, [entry(name="a\tb")])
        self.assertFalse(self.path.exists())

    def test_header_must_hold_the_requested_columns(self):
        self.path.write_text("addr\tkind\tname\tsize\n60000000\tfunction\tf\t4\n")
        with self.assertRaises(LedgerError):
            L.read_entries(self.path)
        got = L.read_entries(self.path, columns=("addr", "kind", "name", "size"))
        self.assertEqual(got[0]["name"], "f")

    def test_set_fields_rewrites_only_its_line(self):
        L.write_entries(self.path, [entry("60000000"), entry("60000004"),
                                    entry(kind="external", name="_Zx", origin="nnsdk")])
        before = self.path.read_text().splitlines()
        changed = L.set_fields(self.path, "60000004",
                               {"decompiled": "true", "unit": "nEnemy/cEm001"})
        self.assertEqual(changed, ["decompiled", "unit"])
        after = self.path.read_text().splitlines()
        self.assertEqual([i for i, (a, b) in enumerate(zip(before, after)) if a != b], [2])
        self.assertEqual(L.set_fields(self.path, "60000004", {"decompiled": "true"}), [])

    def test_set_fields_finds_externals_by_name(self):
        L.write_entries(self.path, [entry("60000000"),
                                    entry(kind="external", name="_Zx", origin="nnsdk")])
        self.assertEqual(L.set_fields(self.path, "_Zx", {"bind": "WEAK"}), ["bind"])
        self.assertEqual(L.read_entries(self.path)[1]["bind"], "WEAK")

    def test_set_fields_errors(self):
        L.write_entries(self.path, [entry("60000000")])
        with self.assertRaises(LedgerError):
            L.set_fields(self.path, "60000000", {"nope": "x"})
        with self.assertRaises(LedgerError):
            L.set_fields(self.path, "60000008", {"decompiled": "true"})
        with self.assertRaises(LedgerError):
            L.set_fields(self.path, "60000000", {"name": "a\nb"})


class BlockTests(unittest.TestCase):
    def test_reads_content_blocks_and_finds_an_address(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "inventory.blocks.tsv"
            path.write_text("block\tblock_class\taddr\tsize\n"
                            ".data\tcontent\t6172f000\t16\n"
                            ".got\tmetadata\t61838ae8\t8\n"
                            ".text\tcontent\t60000000\t32\n")
            blocks = L.read_blocks(path)
            self.assertEqual([b.name for b in blocks], [".text", ".data"])
            self.assertEqual(len(L.read_blocks(path, content_only=False)), 3)
            self.assertEqual(L.block_of("6000001c", blocks).name, ".text")
            self.assertIsNone(L.block_of(0x60000020, blocks))
            self.assertEqual(L.block_of(0x6172f00f, blocks).name, ".data")
            self.assertIsNone(L.block_of(0x50000000, blocks))

    def test_missing_table_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(LedgerError):
                L.read_blocks(Path(tmp) / "inventory.blocks.tsv")


class ProgressTests(unittest.TestCase):
    def test_only_capcom_entries_with_bytes_count(self):
        self.assertTrue(L.counted(entry()))
        self.assertTrue(L.counted(entry(origin="mt")))
        self.assertTrue(L.counted(entry(kind="vtable", addr="6172f000")))
        self.assertFalse(L.counted(entry(origin="nex")))
        self.assertFalse(L.counted(entry(origin="unknown")))
        self.assertFalse(L.counted(entry(size="0")))
        self.assertFalse(L.counted(entry(kind="external", origin="game")))

    def test_decompiled_needs_counted(self):
        self.assertTrue(L.decompiled(entry(decompiled="true")))
        self.assertFalse(L.decompiled(entry(decompiled="false")))
        lib = entry(origin="curl", decompiled="true")
        self.assertTrue(L.marked_decompiled(lib))
        self.assertFalse(L.decompiled(lib))

    def test_progress_buckets(self):
        entries = [entry("60000000", size="8", decompiled="true"),
                   entry("60000008", size="4", origin="mt"),
                   entry("6172f000", kind="data", size="16", decompiled="true"),
                   entry("60000010", size="100", origin="nex", decompiled="true"),
                   entry(kind="external", origin="nnsdk")]
        p = L.progress(entries)
        self.assertEqual(p["all"]["functions"], {"total": 2, "decompiled": 1,
                                                 "total_bytes": 12, "decompiled_bytes": 8})
        self.assertEqual(p["all"]["entries"], {"total": 3, "decompiled": 2,
                                               "total_bytes": 28, "decompiled_bytes": 24})
        self.assertEqual(p["game"]["entries"]["total"], 2)
        self.assertEqual(p["mt"]["functions"], {"total": 1, "decompiled": 0,
                                                "total_bytes": 4, "decompiled_bytes": 0})
        doubled = L.progress(entries, extent=lambda e: 2 * int(e["size"]))
        self.assertEqual(doubled["all"]["entries"]["total_bytes"], 56)


if __name__ == "__main__":
    unittest.main()
