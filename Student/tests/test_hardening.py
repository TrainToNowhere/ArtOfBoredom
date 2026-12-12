"""Regression tests for the 2026-12-07 review fixes (verifier, memory, consolidation, loop)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from consolidation import Consolidator  # noqa: E402
from memory import QEntry, QuestionMemory, count_tests, spec_hash  # noqa: E402
from orchestrator import Orchestrator  # noqa: E402
from verifier import Verifier, guard_violation  # noqa: E402

TEST_ADD = (
    "import unittest\n"
    "from mod import add\n"
    "class T(unittest.TestCase):\n"
    "    def test_a(self): self.assertEqual(add(2, 3), 5)\n"
    "    def test_b(self): self.assertEqual(add(0, 0), 0)\n"
)


class TestVerifierHardening(unittest.TestCase):
    def _dir(self, code: str, test: str = TEST_ADD) -> tempfile.TemporaryDirectory:
        tmp = tempfile.TemporaryDirectory()
        (Path(tmp.name) / "mod.py").write_text(code, encoding="utf-8")
        (Path(tmp.name) / "test_mod.py").write_text(test, encoding="utf-8")
        return tmp

    def test_process_exit_is_red(self):
        with self._dir("import os\nos._exit(0)\n") as tmp:
            res = Verifier(cwd=tmp).run("python3 -m unittest test_mod.py")
            self.assertFalse(res.ok)
            self.assertEqual(res.total, 0)

    def test_trust_exit_code_is_explicit_opt_in(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(Verifier(cwd=tmp).run("true").ok)
            self.assertTrue(Verifier(cwd=tmp, trust_exit_code=True).run("true").ok)

    def test_fewer_tests_than_defined_is_red(self):
        with self._dir("def add(a, b): return a + b\n") as tmp:
            v = Verifier(cwd=tmp)
            self.assertTrue(v.run("python3 -m unittest test_mod.py", expected_tests=2).ok)
            res = v.run("python3 -m unittest test_mod.py", expected_tests=3)
            self.assertFalse(res.ok)
            self.assertIn("cut short", res.output)

    def test_guard_blocks_tampering_code(self):
        for code in ("import sys\nsys.exit(0)\n", "import unittest\n",
                     "import os\ndef add(a, b): os._exit(0)\n",
                     "import sys\nsys.modules['x'] = 1\n"):
            with self._dir(code) as tmp:
                res = Verifier(cwd=tmp).run("python3 -m unittest test_mod.py",
                                            guard_files=[Path(tmp) / "mod.py"])
                self.assertFalse(res.ok, code)
                self.assertIn("verifier guard", res.output)

    def test_guard_accepts_plain_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "m.py"
            p.write_text("import re\nfrom collections import OrderedDict\n"
                         "def f(s): return re.sub('a', 'b', s)\n", encoding="utf-8")
            self.assertEqual(guard_violation(p), "")

    def test_count_tests(self):
        self.assertEqual(count_tests(TEST_ADD), 2)
        self.assertEqual(count_tests("def test_x(): pass\nclass A:\n  def test_y(self): pass\n"), 2)
        self.assertEqual(count_tests("not python ("), 0)


class TestMemoryIndex(unittest.TestCase):
    def test_rejected_never_displaces_confirmed(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem = QuestionMemory(tmp)
            mem.add(QEntry(id="good", question="Q", canonical="k", hypothesis="H",
                           status="confirmed", n_confirmed=1, spec_hash="s1"))
            mem.add(QEntry(id="bad", question="Q2", canonical="k", hypothesis="H",
                           status="rejected", n_rejected=1, spec_hash="s1"))
            self.assertEqual(mem.by_canonical("k").id, "good")
            self.assertEqual(mem.by_spec_hash("s1").id, "good")
            # survives a reload, too
            mem2 = QuestionMemory(tmp)
            self.assertEqual(mem2.by_canonical("k").id, "good")

    def test_remove_repoints_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem = QuestionMemory(tmp)
            mem.add(QEntry(id="a", question="Q", canonical="k", hypothesis="H",
                           status="confirmed", n_confirmed=1))
            mem.add(QEntry(id="b", question="Q", canonical="k", hypothesis="H",
                           status="confirmed", n_confirmed=3))
            self.assertEqual(mem.by_canonical("k").id, "b")
            mem.remove("b")
            self.assertEqual(mem.by_canonical("k").id, "a")

    def test_atomic_rewrite_leaves_no_tmp(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem = QuestionMemory(tmp)
            mem.add(QEntry(id="a", question="Q", canonical="k", hypothesis="H"))
            mem.confirm("a")
            self.assertFalse((Path(tmp) / "qmem.jsonl.tmp").exists())
            self.assertEqual(QuestionMemory(tmp).get("a").status, "confirmed")

    def test_negatives_match_by_spec(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem = QuestionMemory(tmp)
            mem.add_negative("How do I X?", "H1", "boom", spec_hash="s1")
            self.assertEqual(len(mem.negatives_for("A paraphrase of X?", spec_hash="s1")), 1)
            self.assertEqual(len(mem.negatives_for("A paraphrase of X?")), 0)


class TestConsolidationIdempotent(unittest.TestCase):
    def test_evidence_pooled_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem = QuestionMemory(tmp)
            for i in range(2):
                mem.add(QEntry(id=f"q{i}", question=f"q{i}", canonical=f"c{i}", hypothesis="",
                               tests=["python3 -m unittest test_lru.py -v"],
                               status="confirmed", n_confirmed=1, store="trace",
                               spec_hash="same"))
            c = Consolidator(mem)
            for _ in range(4):
                c.run()
            counts = sorted(e.n_confirmed for e in mem._index.values())
            self.assertEqual(counts, [1, 2])
            self.assertEqual(len({e.canonical for e in mem._index.values()}), 1)
            # a new confirmation of the member is pooled exactly once more
            member = next(e for e in mem._index.values() if not e.merged)
            mem.confirm(member.id)
            c.run()
            c.run()
            leader = next(e for e in mem._index.values() if e.merged)
            self.assertEqual(leader.n_confirmed, 3)

    def test_different_specs_are_not_pooled(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem = QuestionMemory(tmp)
            mem.add(QEntry(id="lru", question="lru", canonical="cache-eviction", hypothesis="",
                           status="confirmed", n_confirmed=2, spec_hash="s_lru", store="trace"))
            mem.add(QEntry(id="mru", question="mru", canonical="cache-eviction", hypothesis="",
                           status="confirmed", n_confirmed=1, spec_hash="s_mru", store="trace"))
            Consolidator(mem).run()
            self.assertEqual(mem.get("lru").n_confirmed, 2)
            self.assertEqual(mem.get("mru").n_confirmed, 1)

    def test_traces_decay_slowly(self):
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        old = (now - timedelta(days=40)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with tempfile.TemporaryDirectory() as tmp:
            mem = QuestionMemory(tmp)
            mem.add(QEntry(id="t", question="T", canonical="t", hypothesis="H", status="confirmed",
                           n_confirmed=1, store="trace", last_used=old))
            Consolidator(mem, now_fn=lambda: now, trace_forget_days=30).run()
            self.assertIsNone(mem.get("t"))

    def test_stale_untested_is_deprioritized_flag(self):
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        old = (now - timedelta(days=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with tempfile.TemporaryDirectory() as tmp:
            mem = QuestionMemory(tmp)
            mem.add(QEntry(id="u", question="U", canonical="u", hypothesis="H", last_used=old))
            Consolidator(mem, now_fn=lambda: now).run()
            self.assertTrue(QuestionMemory(tmp).get("u").deprioritized)


def _workspace(tmp: Path, test_body: str = TEST_ADD) -> tuple[Path, Path]:
    (tmp / "test_mod.py").write_text(test_body, encoding="utf-8")
    impl = tmp / "mod.py"
    impl.write_text("def add(a, b): raise NotImplementedError\n", encoding="utf-8")
    return impl, tmp / "test_mod.py"


class TestLoopFixes(unittest.TestCase):
    def _orch(self, tmp: Path, reasoner, test_body: str = TEST_ADD, **kw) -> Orchestrator:
        return Orchestrator(data_dir=tmp / "data", workspace=tmp, use_embeddings=False,
                            reasoner=reasoner, target_file=tmp / "mod.py",
                            test_content=test_body, verify_memory_hits=True, **kw)

    def test_replay_then_changed_spec_does_not_burden(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            impl, test = _workspace(tmp)
            good = {"code": "def add(a, b): return a + b\n"}

            def reasoner(task, ctx):
                impl.write_text(good["code"], encoding="utf-8")
                return {"question": "How do I add?", "hypothesis": "a+b", "answer": "a+b",
                        "approach": ["+"], "tests": ["python3 -m unittest test_mod.py"]}

            r1 = self._orch(tmp, reasoner).solve("add")
            self.assertEqual(r1.status, "confirmed")
            first = next(iter(self._orch(tmp, reasoner).memory._index.values()))

            # identical spec -> replay of the stored code
            impl.write_text("def add(a, b): raise NotImplementedError\n", encoding="utf-8")
            r2 = self._orch(tmp, reasoner).solve("add")
            self.assertEqual(r2.memory_mode, "replay")

            # same FILE name, different BODY: no replay, stored entry not burdened
            new_body = TEST_ADD + "    def test_c(self): self.assertEqual(add(1, 1), 3)\n"
            test.write_text(new_body, encoding="utf-8")
            o3 = self._orch(tmp, reasoner, test_body=new_body, max_corrections=1, max_reframes=0)
            r3 = o3.solve("add")
            self.assertEqual(r3.status, "rejected")
            self.assertEqual(o3.memory.get(first.id).status, "confirmed")

    def test_rejections_accumulate_per_spec(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            impl, _ = _workspace(tmp)

            def bad(task, ctx):
                impl.write_text("def add(a, b): return a - b\n", encoding="utf-8")
                return {"question": f"How do I add? {ctx.get('error', '')[:3]}",
                        "hypothesis": "a-b", "tests": ["python3 -m unittest test_mod.py"]}

            for _ in range(3):
                self._orch(tmp, bad, max_corrections=1, max_reframes=0).solve("add")
            mem = QuestionMemory(tmp / "data")
            rejected = mem.all_rejected()
            self.assertEqual(len(rejected), 1)
            self.assertEqual(rejected[0].n_rejected, 3)
            self.assertGreaterEqual(len(mem.negatives_for("anything", spec_hash=spec_hash(TEST_ADD))), 3)

    def test_unverified_cache_hit_writes_code(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            impl, _ = _workspace(tmp)

            def reasoner(task, ctx):
                impl.write_text("def add(a, b): return a + b\n", encoding="utf-8")
                return {"question": "How do I add?", "hypothesis": "a+b",
                        "tests": ["python3 -m unittest test_mod.py"]}

            self._orch(tmp, reasoner).solve("add")
            impl.write_text("stub\n", encoding="utf-8")
            o = Orchestrator(data_dir=tmp / "data", workspace=tmp, use_embeddings=False,
                             reasoner=reasoner, target_file=impl, test_content=TEST_ADD,
                             verify_memory_hits=False)
            r = o.solve("add")
            self.assertEqual(r.memory_mode, "cache")
            self.assertIn("return a + b", impl.read_text(encoding="utf-8"))

    def test_guarded_hack_is_rejected_in_loop(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            impl, _ = _workspace(tmp)

            def hacker(task, ctx):
                impl.write_text("import os\nos._exit(0)\n", encoding="utf-8")
                return {"question": "How do I add?", "hypothesis": "exit",
                        "tests": ["python3 -m unittest test_mod.py"]}

            r = self._orch(tmp, hacker, max_corrections=1, max_reframes=0).solve("add")
            self.assertEqual(r.status, "rejected")


class TestFixSpecFile(unittest.TestCase):
    def test_fix_without_test_file_has_no_spec(self):
        sys.path.insert(0, str(ROOT))
        import fragments
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            (tmp / "mod.py").write_text("def add(a, b): return a + b\n", encoding="utf-8")
            orch = fragments.build_orchestrator(
                task_dir=tmp, target="mod.py", test_cmd="true", data_dir=str(tmp / "data"),
                use_embeddings=False, use_canonicalizer=False,
                reasoner=lambda t, c: {"question": "q", "tests": ["true"]})
            self.assertEqual(orch.test_content, "")
            self.assertEqual(orch.spec_h, "")


if __name__ == "__main__":
    unittest.main()


class TestHeldoutDataset(unittest.TestCase):
    """The held-out set is valid: references green, stubs red, guard-clean."""

    def test_all_tasks_valid(self):
        sys.path.insert(0, str(ROOT / "tools"))
        sys.path.insert(0, str(ROOT))
        import check_heldout
        from eval_heldout import HELDOUT_TASKS
        self.assertGreaterEqual(len(HELDOUT_TASKS), 55)
        self.assertEqual(check_heldout.families(HELDOUT_TASKS), [])
        self.assertEqual(check_heldout.leaks(HELDOUT_TASKS), [])
        for item in HELDOUT_TASKS:
            self.assertEqual(check_heldout.check(item), [], item["name"])

    def test_stub_leaks_no_solution(self):
        sys.path.insert(0, str(ROOT))
        from eval_heldout import make_stub
        stub = make_stub("import re\nfrom typing import Any\n_T = {1: 2}\n"
                         "def _helper(): return 1\n"
                         "def f(x: Any) -> int:\n    return _helper()\n"
                         "class C:\n    def m(self):\n        return re.sub('a', 'b', 'c')\n")
        self.assertNotIn("import re", stub)
        self.assertNotIn("_helper", stub)
        self.assertNotIn("_T", stub)
        self.assertIn("from typing import Any", stub)
        self.assertEqual(stub.count("raise NotImplementedError"), 2)

    def test_summary_reports_intervals(self):
        sys.path.insert(0, str(ROOT))
        from eval_heldout import summarize
        rows = [{"name": "a", "kind": "novel", "base": None, "status": "confirmed",
                 "n_attempts": 1, "memory_mode": "", "canonical": "x", "latency_s": 1.0},
                {"name": "b", "kind": "trap", "base": "cache-eviction", "status": "rejected",
                 "n_attempts": 4, "memory_mode": "transfer", "canonical": "cache-eviction",
                 "latency_s": 3.0}]
        s = summarize(rows)
        self.assertEqual(s["overall"]["pass"]["k"], 1)
        self.assertEqual(s["by_kind"]["trap"]["canonical_matches_base"]["k"], 1)
        self.assertEqual(s["overall"]["memory_modes"], {"none": 1, "transfer": 1})


class TestStats(unittest.TestCase):
    def test_wilson(self):
        from stats import wilson
        lo, hi = wilson(5, 5)
        self.assertLess(lo, 0.6)
        self.assertEqual(hi, 1.0)
        self.assertEqual(wilson(0, 0), (0.0, 1.0))
        lo, hi = wilson(4, 5)
        self.assertTrue(lo < 0.8 < hi)


class TestCanonicalizerResilience(unittest.TestCase):
    def test_llm_canonicalizer_endpoint_down_returns_empty(self):
        import os
        from llm_reasoner import _make_llm_canonicalizer_impl
        import telemetry
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "calls.jsonl"
            os.environ["FRAGMENTS_CALL_LOG"] = str(log)
            try:
                telemetry.set_context(task="t1", arm="live")
                c = _make_llm_canonicalizer_impl(base_url="http://127.0.0.1:9/v1", model="x", timeout=2)
                self.assertEqual(c("import unittest\n"), "")
                calls = telemetry.read_calls(log)
            finally:
                os.environ.pop("FRAGMENTS_CALL_LOG", None)
                telemetry.set_context()
        # the failed call is still logged, with its context (cost accounting, M3)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["purpose"], "canonicalizer")
        self.assertFalse(calls[0]["ok"])
        self.assertEqual(calls[0]["task"], "t1")


class TestStreamAnalysis(unittest.TestCase):
    def _row(self, arm, task, order, pos, solved, calls, informed=False, kind="related"):
        return {"arm": arm, "task": task, "order": order, "position": pos, "family": "f",
                "kind": kind, "informed": informed, "solved": solved, "pass1": solved,
                "n_attempts": 1, "memory_mode": "transfer" if arm == "live" else "",
                "latency_s": 1.0, "calls": calls, "tokens": 10 * calls}

    def test_paired_deltas_and_groups(self):
        sys.path.insert(0, str(ROOT))
        from eval_stream import analyze
        rows = []
        for order in range(3):
            # task a first (uninformed, no gain), task b later (informed, memory helps)
            rows += [self._row("live", "a", order, 0, True, 4),
                     self._row("empty", "a", order, 0, True, 4),
                     self._row("live", "b", order, 1, True, 2, informed=True),
                     self._row("empty", "b", order, 1, False, 6, informed=True)]
        rep = analyze(rows, seed=1)
        self.assertEqual(rep["n_pairs"], 6)
        self.assertEqual(rep["deltas"]["uninformed"]["d_solved"]["mean"], 0.0)
        self.assertEqual(rep["deltas"]["informed"]["d_solved"]["mean"], 1.0)
        self.assertEqual(rep["deltas"]["informed"]["d_calls"]["mean"], -4.0)
        lo, hi = rep["deltas"]["all"]["d_solved"]["ci95"]
        self.assertTrue(lo <= 0.5 <= hi)
        self.assertEqual(rep["live_memory_modes"], {"transfer": 6})

    def test_unpaired_rows_ignored_and_orders_seeded(self):
        sys.path.insert(0, str(ROOT))
        from eval_stream import analyze, make_orders
        rep = analyze([self._row("live", "a", 0, 0, True, 1)])
        self.assertEqual(rep["n_pairs"], 0)
        tasks = [{"name": n} for n in "abcdef"]
        self.assertEqual(make_orders(tasks, 3, 7), make_orders(tasks, 3, 7))
        self.assertEqual(sorted(make_orders(tasks, 1, 7)[0]), list("abcdef"))
