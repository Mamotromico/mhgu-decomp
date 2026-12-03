"""Tests for the inventory driver: commands, backup, project and output checks.

Ghidra is never started. Run with::

    python3 tests/ghidra/test_inventory.py
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "ghidra"))

import inventory
from inventory import InventoryError

HEADER = "addr\tkind\tsize\tname\tblock\tblock_class\tthunk\tentry\texported\tnoncontig\n"


def make_project(root: Path, name: str = "proj") -> Path:
    (root / f"{name}.gpr").write_text("")
    (root / f"{name}.rep" / "idata").mkdir(parents=True)
    (root / f"{name}.rep" / "idata" / "x.db").write_text("program")
    return root


def write_outputs(out: Path, inventory_rows: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name in inventory.OUTPUTS:
        (out / name).write_text("header\n")
    (out / "inventory.tsv").write_text(HEADER + inventory_rows)


class CommandTests(unittest.TestCase):
    def test_export_is_read_only_and_never_analyses(self):
        cmd = inventory.export_command(Path("/g/analyzeHeadless"), Path("/p"), "proj",
                                       "main.nso", Path("/out"))
        self.assertIn("-readOnly", cmd)
        self.assertIn("-noanalysis", cmd)
        self.assertNotIn("-import", cmd)
        self.assertEqual(cmd[-3:], ["-postScript", "InventoryExport.java", "/out"])

    def test_seed_writes_but_never_analyses(self):
        cmd = inventory.seed_command(Path("/g/analyzeHeadless"), Path("/p"), "proj",
                                     "main.nso", Path("/s/starts.tsv"))
        self.assertNotIn("-readOnly", cmd)
        self.assertIn("-noanalysis", cmd)
        self.assertEqual(cmd[-3:], ["-postScript", "SeedFunctionStarts.java", "/s/starts.tsv"])

    def test_missing_ghidra_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(InventoryError):
                inventory.headless(Path(tmp))


class ProjectTests(unittest.TestCase):
    def test_missing_project_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(InventoryError):
                inventory.check_project(Path(tmp), "proj")

    def test_open_project_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp))
            (root / "proj.lock").write_text("")
            with self.assertRaises(InventoryError):
                inventory.check_project(root, "proj")

    def test_backup_copies_the_whole_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp))
            dest = inventory.backup(root, "proj", stamp="t1")
            self.assertEqual(dest, root / "backups" / "proj-t1")
            self.assertTrue((dest / "proj.gpr").exists())
            self.assertEqual((dest / "proj.rep" / "idata" / "x.db").read_text(), "program")
            with self.assertRaises(InventoryError):
                inventory.backup(root, "proj", stamp="t1")


class OutputTests(unittest.TestCase):
    def test_counts_rows_without_the_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            write_outputs(out, "60000000\tfunction\t4\tf\t.text\tcontent\t0\t0\t0\t0\n")
            counts = inventory.check_export(out)
            self.assertEqual(counts["inventory.tsv"], 1)
            self.assertEqual(counts["inventory.gaps.tsv"], 0)

    def test_an_export_without_functions_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            write_outputs(out, "6172f000\tdata\t4\tD\t.data\tcontent\t0\t0\t0\t0\n")
            with self.assertRaises(InventoryError):
                inventory.check_export(out)

    def test_a_missing_file_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            write_outputs(out, "60000000\tfunction\t4\tf\t.text\tcontent\t0\t0\t0\t0\n")
            (out / "inventory.blocks.tsv").unlink()
            with self.assertRaises(InventoryError):
                inventory.check_export(out)


if __name__ == "__main__":
    unittest.main()
