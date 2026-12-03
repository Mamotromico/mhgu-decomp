"""Tests for ``tools/ledger/revalidate.py``: re-gating every function in ``src/``.

They pin the contract: every function a source file defines is gated, a function the
ledger does not know or a file that does not compile is a failure (never skipped), a
result is a failure iff the gate did not accept it, and the summary is deterministic.

No clang, no Ghidra, no binary: compiling and gating are mocked. Run with::

    python3 tests/ledger/test_revalidate.py
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "ledger"))

import bytegate
import revalidate


def entry(**over) -> dict:
    base = {"addr": "60000000", "kind": "function", "name": "func_60000000", "size": "4"}
    base.update(over)
    return base


class SourcesTests(unittest.TestCase):
    def test_directories_are_walked_and_files_kept_once(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "nEnemy").mkdir()
            a = root / "nEnemy" / "cEm001.cpp"
            b = root / "top.cpp"
            for f in (a, b):
                f.write_text("")
            (root / "nEnemy" / "cEm001.hpp").write_text("")
            self.assertEqual(revalidate.sources([root, a]), sorted([a, b]))

    def test_a_missing_path_yields_nothing(self):
        self.assertEqual(revalidate.sources([Path("/nonexistent/src")]), [])


class GateSourceTests(unittest.TestCase):
    """One compile per file, then one gate per defined function."""

    ENTRIES = [entry(),
               entry(addr="60000010", name="func_60000010", size="8"),
               entry(addr="60000100", name="D_60000100", kind="data")]

    def setUp(self):
        self.ctx = bytegate.GateContext(self.ENTRIES, bytes(0x200), Path("/nso"), None,
                                        spans={"60000000": 4, "60000010": 8})
        self.work = Path(tempfile.mkdtemp())

    def tearDown(self):
        import shutil
        shutil.rmtree(self.work)

    def gate(self, names, gate_ok=True, compile_error=None):
        def fake_gate(_obj, e, _ctx, body):
            ref = bytes(body or 0)
            patched = ref if gate_ok else b"\xff" * len(ref)
            return {"ok": gate_ok, "status": "match" if gate_ok else "mismatch",
                    "patched": patched, "ref": ref, "unresolved": []}
        with mock.patch.object(bytegate, "compile_source",
                               side_effect=compile_error) as comp, \
             mock.patch.object(bytegate, "defined_functions", return_value=names), \
             mock.patch.object(bytegate, "gate_function", side_effect=fake_gate) as gate:
            results = revalidate.gate_source(Path("src/m/a.cpp"), ctx=self.ctx,
                                             toolchain={}, build_config=Path("b.json"),
                                             work=self.work)
        return results, comp, gate

    def test_every_defined_function_is_gated_with_its_extent(self):
        results, comp, gate = self.gate(["func_60000000", "func_60000010"])
        self.assertEqual(comp.call_count, 1)
        self.assertEqual([c.args[3] for c in gate.call_args_list], [4, 8])
        self.assertEqual([(r["addr"], r["ok"]) for r in results],
                         [("60000000", True), ("60000010", True)])

    def test_a_mismatch_carries_its_count_and_words(self):
        results, _comp, _gate = self.gate(["func_60000000"], gate_ok=False)
        self.assertEqual((results[0]["status"], results[0]["diff_count"]), ("mismatch", 4))
        self.assertEqual(results[0]["diff_words"][0]["want"], "00000000")

    def test_a_function_missing_from_the_ledger_fails(self):
        results, _comp, gate = self.gate(["helper"])
        self.assertEqual(results[0]["status"], "not-in-ledger")
        self.assertFalse(results[0]["ok"])
        gate.assert_not_called()

    def test_a_data_name_is_not_gated_as_a_function(self):
        results, _comp, gate = self.gate(["D_60000100"])
        self.assertEqual(results[0]["status"], "not-a-function")
        gate.assert_not_called()

    def test_a_compile_error_is_one_failure_for_the_file(self):
        results, _comp, gate = self.gate(
            ["func_60000000"], compile_error=bytegate.CompileError(1, "x" * 1000))
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["status"], "compile-error")
        self.assertEqual(len(results[0]["detail"]), 400)
        gate.assert_not_called()

    def test_a_missing_extent_is_passed_on_as_none(self):
        self.ctx.spans = {}
        results, _comp, gate = self.gate(["func_60000000"], gate_ok=False)
        self.assertIsNone(gate.call_args.args[3])
        self.assertIn("no function at 60000000", results[0]["detail"])


class SummaryTests(unittest.TestCase):
    RESULTS = [revalidate.record(Path("a.cpp"), "f", ok=True, status="match"),
               revalidate.record(Path("a.cpp"), "g", status="mismatch", diff_count=3),
               revalidate.record(Path("b.cpp"), "", status="compile-error")]

    def test_counts_by_status_with_match_from_ok(self):
        self.assertEqual(revalidate.summarize(self.RESULTS),
                         {"match": 1, "mismatch": 1, "compile-error": 1})

    def test_format_counts_puts_match_first(self):
        self.assertEqual(revalidate.format_counts({"mismatch": 3, "match": 10}),
                         "match=10, mismatch=3")

    def test_report_lists_only_failures(self):
        rep = revalidate.build_report("config/x.json", "clang", "v", self.RESULTS)
        self.assertEqual(rep["total"], 3)
        self.assertEqual([r["name"] for r in rep["failures"]], ["g", ""])

    def test_tsv_skips_matches(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "out.tsv"
            revalidate.write_tsv(p, self.RESULTS)
            lines = p.read_text().splitlines()
        self.assertEqual(lines[0], "source\taddr\tname\tstatus\tdiff_count")
        self.assertEqual(lines[1:], ["a.cpp\t\tg\tmismatch\t3",
                                     "b.cpp\t\t\tcompile-error\t"])


class RemapIncludeTests(unittest.TestCase):
    def test_missing_libcxx_path_follows_the_override(self):
        with tempfile.TemporaryDirectory() as d:
            prefix = Path(d)
            (prefix / "bin").mkdir()
            inc = prefix / "include" / "c++" / "v1"
            inc.mkdir(parents=True)
            clang = str(prefix / "bin" / "clang")
            # A path that cannot exist on a build host: the remap only applies when the
            # installed libc++ directory is missing, so naming a real one makes this test
            # depend on the machine it runs on.
            cflags = ["-target", "armv8a-none-eabi", "-isystem",
                      "/nonexistent-clang/include/c++/v1", "-O2"]
            out = revalidate.remap_include_flags(cflags, clang)
            self.assertEqual(out[3], str(inc))
            self.assertEqual(out[0], "-target")

    def test_existing_path_is_left_alone(self):
        with tempfile.TemporaryDirectory() as d:
            prefix = Path(d)
            (prefix / "bin").mkdir()
            (prefix / "include" / "c++" / "v1").mkdir(parents=True)
            existing = prefix / "real" / "include" / "c++" / "v1"
            existing.mkdir(parents=True)
            cflags = ["-isystem", str(existing)]
            out = revalidate.remap_include_flags(cflags, str(prefix / "bin" / "clang"))
            self.assertEqual(out[1], str(existing))

    def test_bare_name_is_not_remapped(self):
        cflags = ["-isystem", "/nope/include/c++/v1"]
        self.assertEqual(revalidate.remap_include_flags(cflags, "clang"), cflags)


class EffectiveProfileTests(unittest.TestCase):
    def test_clang_override_leaves_the_profile_file_alone(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "base.json"
            src.write_text(json.dumps({"clang": "/original/clang", "cflags": []}))
            data = revalidate.effective_profile(src, "/local/clang")
            self.assertEqual(data["clang"], "/local/clang")
            self.assertEqual(json.loads(src.read_text())["clang"], "/original/clang")

    def test_a_bad_profile_is_a_setup_error(self):
        with self.assertRaises(revalidate.SetupError):
            revalidate.effective_profile(Path("/nonexistent.json"), None)


if __name__ == "__main__":
    unittest.main()
