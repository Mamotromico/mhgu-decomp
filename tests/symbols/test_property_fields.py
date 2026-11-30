"""Tests for the property field table builder.

    python3 tests/symbols/test_property_fields.py
"""

from __future__ import annotations

import csv
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "symbols"))

import property_fields  # noqa: E402

PROP_HEAD = ["class", "func", "index", "name", "type", "flags", "offset", "getter", "setter",
             "w4", "w5", "w6", "w8", "w9", "w10", "w11"]


def write(path: Path, head: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, head, delimiter="\t", lineterminator="\n", restval="")
        w.writeheader()
        w.writerows(rows)


def prop(cls, func, i, name, typ, off, flags=0, w5=""):
    return {"class": cls, "func": func, "index": i, "name": name, "type": hex(typ),
            "flags": hex(flags), "offset": off, "w5": w5}


class PropertyFieldTests(unittest.TestCase):
    def run_tool(self, props):
        dti = [dict(dti="r", name="Root", parent_dti="", size="0x4"),
               dict(dti="b", name="Base", parent_dti="r", size="0x20"),
               dict(dti="s", name="Same", parent_dti="b", size="0x20"),
               dict(dti="x", name="BaseXML", parent_dti="b", size="0x24")]
        slots = [dict(dti="b", slot="4", target="f1"), dict(dti="s", slot="4", target="f1"),
                 dict(dti="x", slot="4", target="f2")]
        classes = [dict(qname=r["name"], dti=r["dti"], size=r["size"]) for r in dti]
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            write(t / "dti" / "dti.tsv", ["dti", "name", "parent_dti", "size"], dti)
            write(t / "dti" / "dti_vtables.tsv", ["dti", "slot", "target"], slots)
            write(t / "classes.tsv", ["qname", "dti", "size"], classes)
            write(t / "props" / "properties.tsv", PROP_HEAD, props)
            sys.argv = ["property_fields.py", "--props", str(t / "props"), "--dti", str(t / "dti"),
                        "--classes", str(t / "classes.tsv"), "-o", str(t / "out.tsv")]
            property_fields.main()
            return property_fields.read_tsv(t / "out.tsv")

    def test_ownership_promotion_alias_array(self):
        rows = self.run_tool([
            prop("Base", "f1", 0, "mPos", 20, "0x4"),
            prop("Base", "f1", 1, "Pos", 20, "0x4", flags=0x20000),       # alias
            prop("Base", "f1", 2, "mVal", 0xc, "0x14", flags=0x200000, w5="0x2"),
            prop("Same", "f1", 0, "mPos", 20, "0x4"),                       # inherited function
            prop("BaseXML", "f2", 0, "mPos", 20, "0x4"),                    # re-declared
            prop("BaseXML", "f2", 1, "mFlag", 3, "0x1c"),                   # exposed ancestor field
            prop("BaseXML", "f2", 2, "mId", 6, "0x20"),
        ])
        got = {(r["class"], r["name"]): (r["offset"], r["count"], r["status"], r["declared_by"]) for r in rows}
        self.assertEqual(got[("Base", "mPos")], ("0x4", "1", "ok", ""))
        self.assertEqual(got[("Base", "Pos")][2], "overlap")
        self.assertEqual(got[("Base", "mVal")], ("0x14", "2", "ok", ""))
        self.assertEqual(got[("Base", "mFlag")], ("0x1c", "1", "ok", "BaseXML"))
        self.assertEqual(got[("BaseXML", "mId")], ("0x20", "1", "ok", ""))
        self.assertNotIn(("Same", "mPos"), got)
        self.assertNotIn(("BaseXML", "mPos"), got)


if __name__ == "__main__":
    unittest.main()
