"""Tests for naming virtual functions from library headers.

    python3 tests/symbols/test_header_virtuals.py
"""

from __future__ import annotations

import csv
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "symbols"))

import header_virtuals  # noqa: E402

HEADER_BASE = """
namespace nn::nex {
class Base : public RootObject {
public:
    virtual ~Base();
    virtual bool Open(const String& name) = 0;  // a comment
    virtual void Close();
    void NotVirtual();
};
}
"""
HEADER_DERIVED = """
namespace nn::nex {
class Derived : public Base {
public:
    virtual ~Derived();
    virtual void Close();
    virtual uint32_t Count() const;
};
class Short : public Base {
    virtual void Extra();
};
}
"""


def write(path: Path, head: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, head, delimiter="\t", lineterminator="\n", restval="")
        w.writeheader()
        w.writerows(rows)


class HeaderVirtualTests(unittest.TestCase):
    def test_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / "h").mkdir()
            (t / "h" / "Base.h").write_text(HEADER_BASE)
            (t / "h" / "Derived.h").write_text(HEADER_DERIVED)
            classes = header_virtuals.parse_headers(t / "h")
            self.assertEqual([m for m, _ in header_virtuals.layout("Derived", classes)],
                             ["~", "~", "Open", "Close", "Count"])
            self.assertEqual(header_virtuals.layout("Derived", classes)[4][1], "uint32_t () const")
            self.assertEqual(header_virtuals.layout("Base", classes)[2][1], "bool (const String&)")

            # Derived matches (5 slots); Short's binary vtable has an extra slot: skipped.
            vt = {"_ZTVN2nn3nex7DerivedE": [0x100, 0x104, 0x108, 0x10c, 0x110],
                  "_ZTVN2nn3nex5ShortE": [0x200, 0x204, 0x208, 0x20c, 0x210, 0x214]}
            ztv = [dict(vtable="1000", sym=s, slot=i, target=f"{a:x}", name="")
                   for s, ts in vt.items() for i, a in enumerate(ts)]
            known = [dict(addr=f"{a:08x}", **{"class": c}, method="", status="class", vtables=1)
                     for c, ts in (("nn::nex::Derived", vt["_ZTVN2nn3nex7DerivedE"]),
                                   ("nn::nex::Short", vt["_ZTVN2nn3nex5ShortE"])) for a in ts]
            write(t / "ztv.tsv", ["vtable", "sym", "slot", "target", "name"], ztv)
            write(t / "vn.tsv", ["addr", "class", "method", "status", "vtables"], known)
            sys.argv = ["header_virtuals.py", "--headers", str(t / "h"), "--ztv", str(t / "ztv.tsv"),
                        "--vtable-names", str(t / "vn.tsv"), "-o", str(t / "out.tsv")]
            header_virtuals.main()
            out = {r["addr"]: r for r in header_virtuals.read_tsv(t / "out.tsv")}
        self.assertEqual(out["00000104"]["method"], "~Derived")
        self.assertEqual(out["0000010c"]["method"], "Close")
        self.assertEqual(out["00000110"]["method"], "Count")
        self.assertNotIn("00000200", out)


if __name__ == "__main__":
    unittest.main()
