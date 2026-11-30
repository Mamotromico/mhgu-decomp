"""Tests for the class table builder.

    python3 tests/symbols/test_class_table.py
"""

from __future__ import annotations

import csv
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "symbols"))

import class_table  # noqa: E402

HEAD = ["dti", "name", "parent_dti", "parent_name", "size", "mydti_vtable",
        "mydti_vtable_sym", "new_instance", "ctor", "vtable", "nslots", "init_func", "note"]


def write(path: Path, rows: list[dict]) -> None:
    path.mkdir(parents=True, exist_ok=True)
    with open(path / "dti.tsv", "w", newline="") as f:
        w = csv.DictWriter(f, HEAD, delimiter="\t", lineterminator="\n", restval="")
        w.writeheader()
        w.writerows(rows)


class ClassTableTests(unittest.TestCase):
    def test_qualified_names_and_order(self):
        donor = [
            dict(dti="1", name="Leaf", parent_dti="2", mydti_vtable_sym="nNs::Leaf::MyDTI::vtable"),
            dict(dti="2", name="Root", parent_dti="", mydti_vtable_sym="Root::MyDTI::vtable"),
            dict(dti="3", name="Outer::In< A >", parent_dti="2",
                 mydti_vtable_sym="nNs::Outer::In<A>::MyDTI::vtable"),
        ]
        target = [
            dict(dti="a", name="Leaf", parent_dti="b", size="0x10"),
            dict(dti="b", name="Root", parent_dti="", size="0x4"),
            dict(dti="c", name="Outer::In< A >", parent_dti="b", size="0x8"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            write(t / "d", donor)
            write(t / "t", target)
            sys.argv = ["class_table.py", "--donor-dti", str(t / "d"), "--target-dti", str(t / "t"),
                        "-o", str(t / "out.tsv")]
            class_table.main()
            rows = class_table.read_tsv(t / "out.tsv")
        self.assertEqual(rows[0]["qname"], "Root")
        self.assertEqual({r["qname"]: r["parent_qname"] for r in rows[1:]},
                         {"nNs::Leaf": "Root", "nNs::Outer::In<A>": "Root"})


if __name__ == "__main__":
    unittest.main()
