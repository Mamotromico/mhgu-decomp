"""Tests for reading library ids and units from Odyssey's file list.

    python3 tests/symbols/test_lib_units.py
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "symbols"))

import lib_units as lu  # noqa: E402

FILE_LIST = """\
UNKNOWN:
  '.text':
  - offset: 0x000024
    size: 316
    label: _init
    status: NotDecompiled
Game/Player.o:
  '.text':
  - offset: 0x0001b8
    size: 340
    label:
    - _ZN6PlayerC1Ev
    - _ZN6PlayerC2Ev
    status: Matching
NintendoSDK/src/NintendoSDK/init/init_Allocator.o:
  '.text':
  - offset: 0x0003d0
    size: 8
    label: free
    status: NotDecompiled
  - offset: 0x0003d8
    size: 8
    label: _ZN2nn4util6SharedEv
    status: NotDecompiled
NintendoSDK-NEX/Externals/curl/siglo/curl_nintendo_shim.o:
  '.text':
  - offset: 0x000400
    size: 8
    label: nnnifmGetCurrentProxySetting
    status: NotDecompiled
NintendoSDK-NEX/src/Core/Core.o:
  '.text':
  - offset: 0x000500
    size: 8
    label:
    - _ZN2nn3nex4CoreC1Ev
    - _ZN2nn3nex4CoreC2Ev
    status: NotDecompiled
  - offset: 0x000508
    size: 8
    label: _ZN2nn4util6SharedEv
    status: NotDecompiled
"""


class FileListTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "file_list.yml"
        self.path.write_text(FILE_LIST)

    def tearDown(self):
        self.tmp.cleanup()

    def test_reads_single_and_listed_labels(self):
        owners = lu.read_file_list(self.path)
        self.assertEqual(owners["_init"], "UNKNOWN")
        self.assertEqual(owners["_ZN6PlayerC2Ev"], "Game/Player.o")
        self.assertEqual(owners["_ZN2nn3nex4CoreC1Ev"], "NintendoSDK-NEX/src/Core/Core.o")

    def test_names_in_two_objects_are_dropped(self):
        self.assertNotIn("_ZN2nn4util6SharedEv", lu.read_file_list(self.path))

    def test_library_names_skip_the_game(self):
        names = lu.library_names(self.path)
        self.assertEqual(names["free"], ("nnsdk", "nnsdk/src/NintendoSDK/init/init_Allocator"))
        self.assertEqual(names["nnnifmGetCurrentProxySetting"],
                         ("curl", "nex/Externals/curl/siglo/curl_nintendo_shim"))
        self.assertEqual(names["_ZN2nn3nex4CoreC2Ev"][0], "nex")
        self.assertNotIn("_ZN6PlayerC1Ev", names)
        self.assertNotIn("_init", names)


class LibraryOfTests(unittest.TestCase):
    def test_roots_and_units(self):
        self.assertEqual(lu.library_of("NintendoSDK-NEX/Extern/wslay/wslay_event.o"),
                         ("wslay", "nex/Extern/wslay/wslay_event"))
        self.assertEqual(lu.library_of("NintendoSDK-NEX/RendezVous/Core/Foo.o"),
                         ("nex", "nex/RendezVous/Core/Foo"))
        self.assertIsNone(lu.library_of("sead/heap/seadHeap.o"))

    def test_units_are_valid_ledger_units(self):
        library, unit = lu.library_of("NintendoSDK-NEX/Externals/curl/lib/vtls/x-509.o")
        self.assertEqual(unit, "nex/Externals/curl/lib/vtls/x_509")
        self.assertEqual(lu.library_of("NintendoSDK/src/3rd/9p.o")[1], "nnsdk/src/_3rd/_9p")


if __name__ == "__main__":
    unittest.main()
