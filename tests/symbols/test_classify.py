"""Tests for deciding each function's origin.

Synthetic address maps: functions 0x10 bytes apart, names chosen per case.

    python3 tests/symbols/test_classify.py
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "symbols"))

import classify as C  # noqa: E402

BASE = 0x60000000


def program(*names):
    """``(starts, names)`` for functions at BASE, BASE+0x10, ... named in order;
    ``None`` is an unnamed function."""
    starts = [BASE + 0x10 * i for i in range(len(names))]
    table = {a: (n or f"FUN_{a:08x}", "") for a, n in zip(starts, names)}
    return starts, table


def calls(callers=None, callees=None):
    return C.Calls(callers or {}, callees or {})


def origins(labels, starts):
    return [labels.origin(a) for a in starts]


class SmallRuns:
    """Shrink the run thresholds so a test program stays short."""

    def setUp(self):
        self.saved = C.MIN_RUN, C.INLINE_RUN
        C.MIN_RUN, C.INLINE_RUN = 3, 2

    def tearDown(self):
        C.MIN_RUN, C.INLINE_RUN = self.saved


class NameTests(unittest.TestCase):
    def test_library_names(self):
        self.assertEqual(C.library_of_name("nn::nex::Core::Core"), "nex")
        self.assertEqual(C.library_of_name("nn::pia::common::Foo::f"), "pia")
        self.assertEqual(C.library_of_name("pead::Thread::run"), "pia")
        self.assertEqual(C.library_of_name("nn::os::CriticalSection::Enter"), "nnsdk")
        self.assertEqual(C.library_of_name("__aeabi_atexit"), "rt")
        self.assertEqual(C.library_of_name("zcalloc"), "zlib")
        self.assertIsNone(C.library_of_name("nEnemy::cEm001::move"))

    def test_capcom_names(self):
        self.assertTrue(C.is_capcom_name("nEnemy::cEm001::move"))
        self.assertTrue(C.is_capcom_name("nnMain"))
        for name in ("FUN_60000000", "thunk_FUN_60000000", "operator.delete", "strlen",
                     "nn::nex::Core::Core", ""):
            self.assertFalse(C.is_capcom_name(name), name)

    def test_templates_seed_nothing(self):
        self.assertEqual(C.seed_layer("MtObject::getDTI"), "mt")
        self.assertEqual(C.seed_layer("nEnemy::cEm001::move"), "game")
        self.assertIsNone(C.seed_layer("MtTypedArray<nEnemy::cX>::~MtTypedArray"))
        self.assertIsNone(C.seed_layer("cHelper::update"))

    def test_split_scope(self):
        self.assertEqual(C.split_scope("A::B<C::D>::f"), ["A", "B<C::D>", "f"])
        self.assertEqual(C.split_scope("f"), ["f"])


class StringTests(unittest.TestCase):
    def test_markers(self):
        self.assertEqual(C.library_of_strings(["Couldn't parse CURLOPT_RESOLVE"]), "curl")
        self.assertEqual(C.library_of_strings(["incorrect header check"]), "zlib")
        self.assertEqual(C.library_of_strings(["stream error"]), "zlib")
        self.assertIsNone(C.library_of_strings(["stream error while loading"]))
        self.assertEqual(C.library_of_strings(["SDK MW+Nintendo+PiaInet-5_2_15"]), "pia")
        self.assertIsNone(C.library_of_strings(["SDK MW+Nintendo+NEX-4", "libcurl"]))
        self.assertIsNone(C.library_of_strings(["NEX header path"]))

    def test_only_unnamed_functions_take_string_labels(self):
        starts, names = program(None, "nEnemy::cEm001::f")
        labels = C.Label()
        strings = {a: ["Curl_poll"] for a in starts}
        self.assertEqual(C.label_strings(starts, names, labels, strings), 1)
        self.assertEqual(origins(labels, starts), ["curl", None])


class RegionTests(SmallRuns, unittest.TestCase):
    def test_short_runs_take_the_surrounding_layer(self):
        seeds = [(1, "game"), (2, "game"), (3, "game"), (4, "mt"), (5, "game"),
                 (6, "game"), (7, "game")]
        self.assertEqual({layer for _, layer in C.smooth_runs(seeds)}, {"game"})

    def test_long_runs_stay(self):
        seeds = [(i, "game") for i in range(3)] + [(i, "mt") for i in range(3, 6)]
        self.assertEqual([layer for _, layer in C.smooth_runs(seeds)],
                         ["game"] * 3 + ["mt"] * 3)

    def test_capcom_functions_between_seeds(self):
        starts, names = program(
            "nEnemy::a", "cStateMachineBase::f", "nEnemy::b", "uPlayer::c",
            "cHelper::g", "MtObject::d", "MtObject::e", "MtObject::f")
        labels, capcom = C.label_names(starts, names, {})
        boundaries = C.label_regions(capcom, names, labels)
        self.assertEqual(origins(labels, starts),
                         ["game"] * 4 + [None] + ["mt"] * 3)
        self.assertEqual(boundaries, [(starts[3], starts[5])])


class InlineTests(SmallRuns, unittest.TestCase):
    def test_short_library_runs_take_the_host(self):
        starts, names = program(
            "MtNet::a", "nn::nex::String::~String", "nn::pia::Foo::f", "MtNet::b",
            "nn::pia::Bar::g", "nn::os::Lock::Enter", "nn::pia::Bar::h")
        labels, capcom = C.label_names(starts, names, {})
        for a in (starts[0], starts[3]):
            labels[a] = ("mt", "", "region")
        self.assertEqual(C.label_inline(starts, labels, capcom), 3)
        self.assertEqual(origins(labels, starts),
                         ["mt", "mt", "mt", "mt", "pia", "pia", "pia"])

    def test_long_library_runs_stay(self):
        starts, names = program("MtNet::a", "nn::nex::A::a", "nn::nex::B::b",
                                "nn::nex::C::c", "MtNet::b")
        labels, capcom = C.label_names(starts, names, {})
        for a in (starts[0], starts[4]):
            labels[a] = ("mt", "", "region")
        self.assertEqual(C.label_inline(starts, labels, capcom), 0)


class FillTests(unittest.TestCase):
    def test_neighbours_fill_between_equal_origins(self):
        starts, _ = program("a", None, None, "b", None, "c")
        labels = C.Label({starts[0]: ("nex", "nex/src/Core/Core", "odyssey"),
                          starts[3]: ("nex", "nex/src/Core/Core", "odyssey"),
                          starts[5]: ("pia", "", "name")})
        self.assertEqual(C.label_neighbours(starts, labels), 2)
        self.assertEqual(labels[starts[1]], ("nex", "nex/src/Core/Core", "neighbours"))
        self.assertNotIn(starts[4], labels)

    def test_callers_move_a_boundary_but_never_jump(self):
        starts, _ = program("a", None, None, "b")
        caller = 0x70000000
        labels = C.Label({starts[0]: ("game", "", "region"),
                          starts[3]: ("zlib", "", "string"),
                          caller: ("game", "", "region"),
                          caller + 4: ("mt", "", "region")})
        graph = calls({starts[1]: {caller}, starts[2]: {caller + 4}})
        self.assertEqual(C.label_calls(starts, labels, graph), 1)
        self.assertEqual(labels.origin(starts[1]), "game")
        self.assertNotIn(starts[2], labels)

    def test_callers_never_cross(self):
        # game | open (called from mt) | open (called from game) | mt: each sweep stops
        # at the first function that points to the other side.
        starts, _ = program("a", None, None, "b")
        caller = 0x70000000
        labels = C.Label({starts[0]: ("game", "", "region"),
                          starts[3]: ("mt", "", "region"),
                          caller: ("game", "", "region"),
                          caller + 4: ("mt", "", "region")})
        graph = calls({starts[1]: {caller + 4}, starts[2]: {caller}})
        self.assertEqual(C.label_calls(starts, labels, graph), 0)

    def test_functions_without_call_evidence_are_skipped(self):
        # curl | no calls | called from curl | nex: the sweep passes the first.
        starts, _ = program("a", None, None, "b")
        caller = 0x70000000
        labels = C.Label({starts[0]: ("curl", "", "string"),
                          starts[3]: ("nex", "", "name"),
                          caller: ("curl", "", "string")})
        C.fill(starts, labels, calls({starts[2]: {caller}}))
        self.assertEqual(origins(labels, starts)[1:3], ["curl", "curl"])
        self.assertEqual(labels[starts[1]][2], "neighbours")

    def test_callers_come_before_callees(self):
        # Game code calls the engine: a game caller outweighs an engine callee.
        starts, _ = program("a", None, "b")
        labels = C.Label({starts[0]: ("game", "", "region"),
                          starts[2]: ("zlib", "", "string"),
                          0x70000000: ("game", "", "region"),
                          0x70000004: ("mt", "", "region")})
        graph = calls({starts[1]: {0x70000000}}, {starts[1]: {0x70000004}})
        self.assertEqual(C.call_verdict(starts[1], labels, graph), "game")
        uncalled = calls({}, {starts[1]: {0x70000004}})
        self.assertEqual(C.call_verdict(starts[1], labels, uncalled), "mt")
        self.assertIsNone(C.call_verdict(starts[1], labels, calls()))

    def test_read_refs(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "refs.tsv"
            path.write_text("entry\tindex\tkind\ttarget\ttext\n"
                            "60000010\t0\tcall\t60000040\t\n"
                            "60000010\t1\tcall\t60000010\t\n"
                            "60000020\t0\tstr\t\tCurl_poll\n")
            graph, strings = C.read_refs(path)
        self.assertEqual(graph.callees[0x60000010], {0x60000040})
        self.assertEqual(graph.callers[0x60000040], {0x60000010})
        self.assertNotIn(0x60000010, graph.callers)
        self.assertEqual(strings[0x60000020], ["Curl_poll"])

    def test_callers_grow_a_boundary_inward(self):
        starts, _ = program("a", None, None, None, "b")
        caller = 0x70000000
        labels = C.Label({starts[0]: ("game", "", "region"),
                          starts[4]: ("zlib", "", "string"),
                          caller: ("game", "", "region")})
        C.fill(starts, labels, calls({a: {caller} for a in starts[1:3]}))
        self.assertEqual(origins(labels, starts)[1:4], ["game", "game", None])


class ClassifyTests(SmallRuns, unittest.TestCase):
    def test_every_start_gets_a_label(self):
        starts, names = program(
            "nEnemy::a", None, "nEnemy::b", "nEnemy::c", "nn::nex::Core::f", None,
            "nn::nex::Core::g", "__aeabi_memclr")
        labels, _ = C.classify(starts, names, {}, calls(), {})
        self.assertEqual(origins(labels, starts),
                         ["game"] * 4 + ["nex"] * 3 + ["rt"])
        self.assertEqual(labels[starts[1]][2], "neighbours")

    def test_odyssey_sets_library_and_unit(self):
        starts = [BASE]
        names = {BASE: ("free", "free")}
        odyssey = {"free": ("nnsdk", "nnsdk/src/NintendoSDK/init/init_Allocator")}
        labels, _ = C.classify(starts, names, odyssey, calls(), {})
        self.assertEqual(labels[BASE], ("nnsdk", "nnsdk/src/NintendoSDK/init/init_Allocator",
                                        "odyssey"))

    def test_boundary_rows(self):
        starts, names = program("nEnemy::a", None, "MtObject::b")
        labels = C.Label({starts[0]: ("game", "", "region"),
                          starts[1]: ("unknown", "", "none"),
                          starts[2]: ("mt", "", "region")})
        rows = C.boundary_rows(starts, labels, names)
        self.assertEqual([(r["before_origin"], r["after_origin"], r["open_between"])
                          for r in rows], [("game", "mt", "1")])


class DataTests(unittest.TestCase):
    def test_vtables_and_named_objects(self):
        starts, names = program("nEnemy::cEm001::move", "MtNet::Foo::bar",
                                "nn::nex::String::~String")
        labels = C.Label({starts[0]: ("game", "", "region"),
                          starts[1]: ("mt", "", "region"),
                          starts[2]: ("mt", "", "inline")})
        classes = [{"ctor": f"{starts[0]:x}", "new_instance": "", "vtable": "61000000",
                    "mydti_vtable": "61000010"}]
        objects = [{"addr": "61000000", "name": "", "demangled": "vtable for nEnemy::cEm001"},
                   {"addr": "61000020", "name": "", "demangled": "vtable for nn::nex::String"},
                   {"addr": "61000030", "name": "", "demangled": "MtNet::Foo::sTable"},
                   {"addr": "61000040", "name": "", "demangled": "nn::pia::Bar::sValue"},
                   {"addr": "61000050", "name": "", "demangled": "nvn::pfncpp_x"}]
        data = C.classify_data(labels, names, classes, objects)
        self.assertEqual(data[0x61000000], ("game", "", "vtable"))
        self.assertEqual(data[0x61000010], ("game", "", "vtable"))
        self.assertEqual(data[0x61000020], ("mt", "", "scope"))
        self.assertEqual(data[0x61000030], ("mt", "", "scope"))
        self.assertEqual(data[0x61000040], ("pia", "", "name"))
        self.assertEqual(data[0x61000050], ("unknown", "", "none"))


if __name__ == "__main__":
    unittest.main()
