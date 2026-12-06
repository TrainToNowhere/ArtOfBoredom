"""Unit tests for the core Fragments learning machine."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from consolidation import Consolidator
from memory import QEntry, QuestionMemory, make_canonical
from orchestrator import Orchestrator
from reframe import ReframeOperator
from retrieval import Retriever
from verifier import Verifier


class TestMemoryAndRetrieval(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mem = QuestionMemory(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_confirm_reject_and_reload(self):
        e = QEntry(
            id="q_1",
            question="How do I reverse a string in Python?",
            canonical=make_canonical("How do I reverse a string in Python?"),
            hypothesis="Use s[::-1]",
            answer="s[::-1]",
            approach=["slice with step -1"],
            tests=["python3 -m unittest"],
        )
        self.mem.add(e)
        self.assertEqual(self.mem.count(), 1)
        self.assertEqual(self.mem.stats()["untested"], 1)

        self.mem.confirm("q_1", n=2)
        self.assertEqual(self.mem.get("q_1").status, "confirmed")
        self.assertEqual(self.mem.get("q_1").n_confirmed, 2)

        # Reload from disk
        mem2 = QuestionMemory(self.tmp.name)
        self.assertEqual(mem2.count(), 1)
        self.assertEqual(mem2.get("q_1").n_confirmed, 2)

    def test_negative_archive(self):
        self.mem.add_negative(
            question="How to sort?",
            hypothesis="Use list.sorted()",
            reason="AttributeError: 'list' object has no attribute 'sorted'",
        )
        negs = self.mem.negatives_for("How to sort?")
        self.assertEqual(len(negs), 1)
        self.assertIn("AttributeError", negs[0]["reason"])

    def test_retriever_exact_and_bm25(self):
        self.mem.add(
            QEntry(
                id="q_10",
                question="How do I lazy-load an image in Jetpack Compose?",
                canonical=make_canonical("How do I lazy-load an image in Jetpack Compose?"),
                hypothesis="SubcomposeAsyncImage",
                status="confirmed",
                n_confirmed=1,
            )
        )
        self.mem.add(
            QEntry(
                id="q_11",
                question="How do I parse JSON in Python?",
                canonical=make_canonical("How do I parse JSON in Python?"),
                hypothesis="json.loads",
                status="confirmed",
                n_confirmed=1,
            )
        )
        r = Retriever(self.mem)
        # Exact canonical match
        hits = r.retrieve("How do I parse JSON in Python?")
        self.assertEqual(hits[0].id, "q_11")

        # BM25 match
        hits2 = r.retrieve("Jetpack Compose image")
        self.assertTrue(len(hits2) >= 1)
        self.assertEqual(hits2[0].id, "q_10")

    def test_spec_hash_disambiguates_same_canonical(self):
        from memory import QEntry, QuestionMemory, spec_hash
        with tempfile.TemporaryDirectory() as tmp:
            mem = QuestionMemory(tmp)
            mem.add(QEntry(id="lru", question="q", canonical="cache-eviction",
                           spec_hash=spec_hash("lru test body"), hypothesis="H",
                           status="confirmed", n_confirmed=1))
            mem.add(QEntry(id="mru", question="q", canonical="cache-eviction",
                           spec_hash=spec_hash("mru test body"), hypothesis="H",
                           status="confirmed", n_confirmed=1))
            self.assertEqual(mem.by_spec_hash(spec_hash("lru test body")).id, "lru")
            self.assertEqual(mem.by_spec_hash(spec_hash("mru test body")).id, "mru")
            mem2 = QuestionMemory(tmp)  # reload must rebuild the finer index
            self.assertEqual(mem2.by_spec_hash(spec_hash("mru test body")).id, "mru")

    def test_reranker_off_by_default(self):
        import os
        from retrieval import Reranker
        os.environ.pop("RERANK_MODEL", None)
        self.assertIsNone(Reranker().rerank("q", ["a", "b"]))

    def test_reranker_reorders_candidates(self):
        from retrieval import Retriever
        with tempfile.TemporaryDirectory() as tmp:
            mem = QuestionMemory(tmp)
            mem.add(QEntry(id="q1", question="How do I parse JSON in Python?",
                           canonical="json-parsing", hypothesis="H", status="confirmed", n_confirmed=1))
            mem.add(QEntry(id="q2", question="How do I serialize JSON in Python?",
                           canonical="json-serializing", hypothesis="H", status="confirmed", n_confirmed=1))
            r = Retriever(mem, use_embeddings=False)
            self.assertGreaterEqual(len(r.retrieve("handle JSON in Python", top_k=5)), 2)

            class FakeRerank:
                def rerank(self, q, docs):
                    return [1.0 if "serialize" in d else 0.0 for d in docs]

            r.reranker = FakeRerank()
            hits = r.retrieve("handle JSON in Python", top_k=5)
            self.assertEqual(hits[0].id, "q2")


class TestVerifier(unittest.TestCase):
    def test_unittest_pass_and_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "test_sample.py"
            p.write_text(
                "import unittest\n"
                "class T(unittest.TestCase):\n"
                "    def test_ok(self): self.assertEqual(1 + 1, 2)\n",
                encoding="utf-8",
            )
            v = Verifier(cwd=tmp)
            res = v.run("python3 -m unittest test_sample.py")
            self.assertTrue(res.ok)
            self.assertEqual(res.passed, 1)
            self.assertEqual(res.failed, 0)

            p.write_text(
                "import unittest\n"
                "class T(unittest.TestCase):\n"
                "    def test_fail(self): self.assertEqual(1 + 1, 3)\n",
                encoding="utf-8",
            )
            res2 = v.run("python3 -m unittest test_sample.py")
            self.assertFalse(res2.ok)
            self.assertEqual(res2.failed, 1)


class TestReframeAndConsolidation(unittest.TestCase):
    def test_clusters_json_persisted(self):
        import json as _json
        with tempfile.TemporaryDirectory() as tmp:
            mem = QuestionMemory(tmp)
            mem.add(QEntry(id="q1", question="Q1?", canonical="alpha", hypothesis="H", status="confirmed", n_confirmed=1))
            mem.add(QEntry(id="q2", question="Q2?", canonical="alpha", hypothesis="H", status="untested"))
            Consolidator(mem).run()
            p = Path(tmp) / "clusters.json"
            self.assertTrue(p.exists())
            d = _json.loads(p.read_text())
            self.assertIn("clusters", d)
            self.assertEqual(sorted(d["clusters"]["alpha"]), ["q1", "q2"])

    def test_router_routes_to_theme_with_fallback(self):
        from retrieval import Embedder, Retriever
        from router import Router

        class FakeEmbedder:
            """2-d embeddings: theme A near (1,0), theme B near (0,1)."""
            _vocab = {
                "compose": (0.98, 0.10), "jetpack image": (0.97, 0.15),
                "python json": (0.12, 0.97), "parse json": (0.15, 0.96),
            }
            def embed(self, text: str):
                import re
                norm = text.lower().replace("how do i ", "")
                for k, v in self._vocab.items():
                    if k in norm:
                        return list(v)
                return [0.0, 0.0]  # orthogonal: below any routing threshold

        ef = FakeEmbedder()
        with tempfile.TemporaryDirectory() as tmp:
            mem = QuestionMemory(tmp)
            mem.add(QEntry(id="q_a1", question="How do I lazy-load a compose image?",
                           canonical="compose-image-loading", hypothesis="H", status="confirmed",
                           n_confirmed=3, store="trace"))
            mem.add(QEntry(id="q_b1", question="How do I parse json in python?",
                           canonical="python-json-parsing", hypothesis="H", status="confirmed",
                           n_confirmed=3, store="trace"))
            r = Retriever(mem, use_embeddings=True, embedder=ef, use_router=True, route_threshold=0.70)
            self.assertIsNotNone(r.router)
            theme, conf = r.router.route("how do i jetpack image")
            self.assertEqual(theme, "compose-image-loading")
            # routed retrieval resolves to the compose entry
            hits = r.retrieve("how do i jetpack image")
            self.assertEqual(hits[0].id, "q_a1")
            # unrelated query: router falls back (low confidence), global still answers
            theme2, conf2 = r.router.route("completely unrelated topic")
            self.assertIsNone(theme2)
            hits2 = r.retrieve("how do i parse json")
            self.assertEqual(hits2[0].id, "q_b1")

    def test_reframe_archives_negative_and_picks_axis(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem = QuestionMemory(tmp)
            op = ReframeOperator(max_attempts=3)
            plan = op.reframe(
                question="How to load model?",
                hypothesis="import nonexistent_pkg",
                failure_reason="ModuleNotFoundError: No module named 'nonexistent_pkg'",
                memory=mem,
            )
            self.assertEqual(plan.axis, "api")
            self.assertIn("different API", plan.new_question)
            self.assertEqual(len(mem.negatives_for("How to load model?")), 1)

    def test_consolidator_forgets_only_repeatedly_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem = QuestionMemory(tmp)
            mem.add(QEntry(id="q_untested", question="Q1?", canonical="q1", hypothesis="H1", status="untested"))
            mem.add(QEntry(id="q_rej", question="Q2?", canonical="q2", hypothesis="H2", status="rejected", n_rejected=3))
            c = Consolidator(mem)
            stats = c.run()
            self.assertEqual(stats["forgotten"], 1)
            self.assertIsNotNone(mem.get("q_untested"))
            self.assertIsNone(mem.get("q_rej"))

    def test_consolidator_decay_forgets_unused_low_proof_keeps_untested(self):
        from datetime import datetime, timedelta, timezone
        import consolidation as cons_mod

        now = datetime.now(timezone.utc)
        old = now - timedelta(days=10)
        old_ts = old.strftime("%Y-%m-%dT%H:%M:%SZ")
        with tempfile.TemporaryDirectory() as tmp:
            mem = QuestionMemory(tmp)
            mem.add(QEntry(id="q_low", question="L?", canonical="low", hypothesis="H",
                           status="confirmed", n_confirmed=1, last_used=old_ts))
            mem.add(QEntry(id="q_strong", question="S?", canonical="strong", hypothesis="H",
                           status="confirmed", n_confirmed=5, last_used=old_ts))
            mem.add(QEntry(id="q_unused_untested", question="U?", canonical="unt", hypothesis="H",
                           status="untested", last_used=old_ts))
            c = cons_mod.Consolidator(mem, now_fn=lambda: now, forget_days=2.0, deprioritize_days=1.0)
            stats = c.run()
            # low-proof confirmed, unused > forget_days -> forgotten
            self.assertIsNone(mem.get("q_low"))
            # strong proof survives even when unused
            self.assertIsNotNone(mem.get("q_strong"))
            # untested: never deleted, but counted as deprioritized
            self.assertIsNotNone(mem.get("q_unused_untested"))
            self.assertEqual(stats["forgotten"], 1)
            self.assertEqual(stats["deprioritized"], 1)

    def test_traces_protected_from_time_decay(self):
        from datetime import datetime, timedelta, timezone
        import consolidation as cons_mod

        now = datetime.now(timezone.utc)
        old = (now - timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with tempfile.TemporaryDirectory() as tmp:
            mem = QuestionMemory(tmp)
            mem.add(QEntry(id="q_trace", question="T?", canonical="trace", hypothesis="H",
                           status="confirmed", n_confirmed=1, store="trace",
                           code="def f(): pass\n", last_used=old))
            mem.add(QEntry(id="q_qa", question="Q?", canonical="qa", hypothesis="H",
                           status="confirmed", n_confirmed=1, store="qa", last_used=old))
            c = cons_mod.Consolidator(mem, now_fn=lambda: now, forget_days=2.0)
            stats = c.run()
            # trace (procedure/code) survives time-based decay; qa is forgotten
            self.assertIsNotNone(mem.get("q_trace"))
            self.assertIsNone(mem.get("q_qa"))
            self.assertEqual(stats["forgotten"], 1)


class TestOrchestratorLoop(unittest.TestCase):
    def test_correction_then_confirm_then_memory_hit(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            test_file = tmp_path / "test_math.py"
            impl_file = tmp_path / "math_mod.py"
            test_file.write_text(
                "import unittest\n"
                "from math_mod import add\n"
                "class T(unittest.TestCase):\n"
                "    def test_add(self): self.assertEqual(add(2, 3), 5)\n",
                encoding="utf-8",
            )

            calls = {"n": 0}

            def mock_reasoner(task, context):
                calls["n"] += 1
                if calls["n"] == 1:
                    # First attempt: wrong implementation -> RED
                    impl_file.write_text("def add(a, b): return a - b\n", encoding="utf-8")
                    return {
                        "question": "How do I implement add(a, b)?",
                        "hypothesis": "Subtract b from a",
                        "answer": "a - b",
                        "approach": ["return a - b"],
                        "tests": ["python3 -m unittest test_math.py"],
                    }
                # Second attempt (correction after seeing error): right implementation -> GREEN
                impl_file.write_text("def add(a, b): return a + b\n", encoding="utf-8")
                return {
                    "question": "How do I implement add(a, b)?",
                    "hypothesis": "Add a and b",
                    "answer": "a + b",
                    "approach": ["return a + b"],
                    "tests": ["python3 -m unittest test_math.py"],
                }

            orch = Orchestrator(
                data_dir=tmp_path / "data",
                workspace=tmp_path,
                max_corrections=3,
                reasoner=mock_reasoner,
            )
            res = orch.solve("Implement add(a, b)")
            self.assertEqual(res.status, "confirmed")
            self.assertEqual(res.n_attempts, 2)
            self.assertFalse(res.from_memory)

            # Second solve with same question -> memory hit without running tests!
            res2 = orch.solve("Implement add(a, b)")
            self.assertEqual(res2.status, "confirmed")
            self.assertTrue(res2.from_memory)
            self.assertEqual(res2.n_attempts, 0)

    def test_escalation_saves_to_memory(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            test_file = tmp_path / "test_mul.py"
            impl_file = tmp_path / "mul_mod.py"
            test_file.write_text(
                "import unittest\n"
                "from mul_mod import mul\n"
                "class T(unittest.TestCase):\n"
                "    def test_mul(self): self.assertEqual(mul(3, 4), 12)\n",
                encoding="utf-8",
            )

            def weak_reasoner(task, context):
                impl_file.write_text("def mul(a, b): return a + b\n", encoding="utf-8")
                return {
                    "question": "How to multiply?",
                    "hypothesis": "add them",
                    "tests": ["python3 -m unittest test_mul.py"],
                }

            def strong_reasoner(task, context):
                impl_file.write_text("def mul(a, b): return a * b\n", encoding="utf-8")
                return {
                    "question": "How to multiply?",
                    "hypothesis": "use *",
                    "answer": "a * b",
                    "approach": ["return a * b"],
                    "tests": ["python3 -m unittest test_mul.py"],
                }

            orch = Orchestrator(
                data_dir=tmp_path / "data",
                workspace=tmp_path,
                max_corrections=1,
                max_reframes=0,
                use_embeddings=False,
                reasoner=weak_reasoner,
                escalate_reasoner=strong_reasoner,
            )
            res = orch.solve("Implement mul(a, b)")
            self.assertEqual(res.status, "confirmed")
            self.assertEqual(orch.memory.stats()["confirmed"], 1)
            entry = list(orch.memory._index.values())[0]
            self.assertEqual(entry.source, "escalated")


class TestColibriCanonicalizer(unittest.TestCase):
    """Deterministic decision-channel canonicalizer (colibri /v1/systemone)."""

    def test_vocabulary_has_building_blocks(self):
        from llm_reasoner import CANONICAL_LABELS
        for key in ("string-formatting", "run-length-compression", "cache-eviction",
                    "version-compare", "json-path-lookup", "other"):
            self.assertIn(key, CANONICAL_LABELS)
            self.assertTrue(CANONICAL_LABELS[key])

    def test_confident_choice_is_used(self):
        from llm_reasoner import make_colibri_canonicalizer
        c = make_colibri_canonicalizer(
            ask_fn=lambda s, i, cr: {"choice": "version-compare", "confidence": 0.99},
            fallback=lambda s: "llm-key")
        self.assertEqual(c("test_a"), "version-compare")

    def test_low_confidence_falls_back(self):
        from llm_reasoner import make_colibri_canonicalizer
        c = make_colibri_canonicalizer(
            ask_fn=lambda s, i, cr: {"choice": "other", "confidence": 0.99},
            fallback=lambda s: "llm-key")
        self.assertEqual(c("test_b"), "llm-key")

    def test_endpoint_down_falls_back(self):
        from llm_reasoner import make_colibri_canonicalizer

        def boom(s, i, cr):
            raise RuntimeError("endpoint down")

        c = make_colibri_canonicalizer(ask_fn=boom, fallback=lambda s: "llm-key")
        self.assertEqual(c("test_c"), "llm-key")

    def test_cache_avoids_second_call(self):
        from llm_reasoner import make_colibri_canonicalizer
        calls = {"n": 0}

        def ask(s, i, cr):
            calls["n"] += 1
            return {"choice": "fibonacci", "confidence": 1.0}

        c = make_colibri_canonicalizer(ask_fn=ask)
        self.assertEqual(c("same_body"), "fibonacci")
        self.assertEqual(c("same_body"), "fibonacci")
        self.assertEqual(calls["n"], 1)


class TestJsonExtract(unittest.TestCase):
    """Robust JSON extraction from prose/fenced model output (§2 reliability)."""

    def test_extract_from_prose_fence_and_strings(self):
        import sys as _sys
        from pathlib import Path as _P
        _sys.path.insert(0, str(_P(__file__).resolve().parent.parent / "src"))
        from llm_reasoner import _extract_json
        self.assertEqual(_extract_json('answer: {"a": 1} ok'), '{"a": 1}')
        self.assertEqual(_extract_json('```json\n{"a": {"b": 2}}\n```'), '{"a": {"b": 2}}')
        # a brace inside a string must not close the object
        self.assertEqual(_extract_json('{"s": "}", "n": 2}'), '{"s": "}", "n": 2}')


class TestThemeReasoner(unittest.TestCase):
    """Router-selected specialist: pick the served model by building block (§6.1)."""

    def test_picks_model_by_block(self):
        import sys as _sys
        import tempfile
        from pathlib import Path as _P
        _sys.path.insert(0, str(_P(__file__).resolve().parent.parent / "src"))
        from llm_reasoner import make_theme_reasoner
        captured = {}

        def factory(target_file, test_file, model_override=None, temperature_override=None):
            captured["model"] = model_override
            return lambda t, c: {}

        with tempfile.TemporaryDirectory() as tmp:
            d = _P(tmp)
            (d / "x.py").write_text("def f(): pass\n")
            (d / "test_x.py").write_text("import unittest\n")
            make_theme_reasoner(str(d / "x.py"), "test_x.py",
                                {"version-compare": "numeric"}, default_model="generalist",
                                canonicalizer=lambda tc: "version-compare",
                                reasoner_factory=factory)
            self.assertEqual(captured["model"], "numeric")
            make_theme_reasoner(str(d / "x.py"), "test_x.py", {}, default_model="generalist",
                                canonicalizer=lambda tc: "string-formatting",
                                reasoner_factory=factory)
            self.assertEqual(captured["model"], "generalist")


class TestIndexRepo(unittest.TestCase):
    def test_imported_modules(self):
        import sys as _sys
        from pathlib import Path as _P
        _sys.path.insert(0, str(_P(__file__).resolve().parent.parent / "tools"))
        import index_repo as ir
        src = "import os\nfrom calc import add\nfrom a.b import c\nimport unittest\n"
        self.assertEqual(ir.imported_modules(src), ["a", "calc", "os", "unittest"])


class TestHumanReviewSample(unittest.TestCase):
    def test_stratified_sample_is_bounded(self):
        import sys as _sys
        from pathlib import Path as _P
        _sys.path.insert(0, str(_P(__file__).resolve().parent.parent / "tools"))
        import human_review_sample as hr
        rows = ([{"task": "a", "messages": [{"content": "p"}, {"content": "c"}]}] * 4
                + [{"task": "b", "messages": [{"content": "p"}, {"content": "c"}]}] * 3)
        out = hr.sample(rows, 5, 1)
        self.assertEqual(len(out), 5)
        self.assertEqual(hr.sample(rows, 5, 1), out)  # deterministic


class TestTestAuthor(unittest.TestCase):
    """T16 test-author non-vacuity check (§12)."""

    def test_non_vacuous_vs_vacuous(self):
        import sys as _sys
        from pathlib import Path as _P
        _sys.path.insert(0, str(_P(__file__).resolve().parent.parent / "tools"))
        import test_author as ta
        ref = "def fib(n):\n    a, b = 0, 1\n    for _ in range(n): a, b = b, a + b\n    return a\n"
        stub = "raise NotImplementedError\n"
        good = ("import unittest\nfrom fib import fib\n"
                "class T(unittest.TestCase):\n    def test(self): self.assertEqual(fib(5), 5)\n")
        self.assertTrue(ta.validate_test(good, "fib", "T", ref, stub)["non_vacuous"])
        vacuous = "import unittest\nclass T(unittest.TestCase):\n    def test(self): pass\n"
        self.assertFalse(ta.validate_test(vacuous, "fib", "T", ref, stub)["non_vacuous"])


class TestMakeSplit(unittest.TestCase):
    """Deterministic 60/20/20 split (CONCEPT_LONG §9/§12)."""

    def test_partitions_and_is_deterministic(self):
        import sys as _sys
        from pathlib import Path as _P
        _sys.path.insert(0, str(_P(__file__).resolve().parent.parent / "tools"))
        import make_split as ms
        rows = [{"task": "a"}, {"task": "b"}, {"task": "a"}, {"task": "b"}, {"task": "a"}]
        a = ms.split_rows(rows, (0.6, 0.2, 0.2), 42, "task")
        b = ms.split_rows(rows, (0.6, 0.2, 0.2), 42, "task")
        self.assertEqual(a, b)
        self.assertEqual(sum(len(v) for v in a.values()), len(rows))


class TestFragmentsCLI(unittest.TestCase):
    """`fragments solve` assembles the loop and runs it (offline mock reasoner)."""

    def test_build_orchestrator_and_solve(self):
        import sys as _sys
        import tempfile
        from pathlib import Path as _P
        root = _P(__file__).resolve().parent.parent
        _sys.path.insert(0, str(root))
        import fragments
        with tempfile.TemporaryDirectory() as tmp:
            d = _P(tmp) / "hello"
            d.mkdir(parents=True)
            (d / "hello.py").write_text("def greet(n): raise NotImplementedError\n")
            (d / "test_hello.py").write_text(
                "import unittest\nfrom hello import greet\n"
                "class T(unittest.TestCase):\n"
                "    def test(self): self.assertEqual(greet('x'), 'Hello, x!')\n")

            def mock(task, ctx):
                (d / "hello.py").write_text("def greet(n): return 'Hello, ' + n + '!'\n")
                return {"question": "q", "hypothesis": "h", "answer": "a",
                        "approach": ["s"], "canonical": "string-formatting",
                        "tests": ["python3 -m unittest test_hello.py"], "code": ""}

            orch = fragments.build_orchestrator(
                task_dir=str(d), target="hello.py", test="test_hello.py",
                data_dir=str(_P(tmp) / "data"), use_embeddings=False,
                use_canonicalizer=False, reasoner=mock)
            res = orch.solve("Implement greet(name)")
            self.assertEqual(res.status, "confirmed")
            self.assertEqual(res.n_attempts, 1)

    def test_reasoner_honours_test_cmd(self):
        import os
        _sys_path = __import__("sys")
        from pathlib import Path as _P
        _sys_path.path.insert(0, str(_P(__file__).resolve().parent.parent / "src"))
        os.environ["TURNS_PROVIDER"] = "custom"
        os.environ.pop("TURNS_BASE_URL", None)
        from llm_reasoner import make_llm_reasoner
        r = make_llm_reasoner("x.py", "test_x.py", test_cmd="pytest -q")
        self.assertEqual(r("do it", {})["tests"], ["pytest -q"])


class TestExpertProfile(unittest.TestCase):
    """MoE expert-routing telemetry parsers (tools/expert_profile.py)."""

    def _ep(self):
        import sys as _sys
        from pathlib import Path as _P
        _sys.path.insert(0, str(_P(__file__).resolve().parent.parent / "tools"))
        import expert_profile as ep
        return ep

    def test_parse_route_trace(self):
        import tempfile
        from pathlib import Path
        ep = self._ep()
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "trace.txt"
            p.write_text("0 0 3 1:0.5 2:0.3\n0 1 3 2:0.6\n1 0 4 5:0.9\n", encoding="utf-8")
            layers = ep.parse_route_trace(p)
            self.assertEqual(sorted(layers), [3, 4])
            self.assertEqual(layers[3][2], 2)
            self.assertEqual(layers[4][5], 1)

    def test_parse_coli_usage_skips_header(self):
        import tempfile
        from pathlib import Path
        ep = self._ep()
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / ".coli_usage"
            p.write_text("-1 28 128\n-2 1 99999\n3 7 5\n3 7 2\n4 1 1\n", encoding="utf-8")
            layers = ep.parse_coli_usage(p)
            self.assertEqual(layers[3][7], 7)
            self.assertEqual(layers[4][1], 1)
            self.assertNotIn(-1, layers)


if __name__ == "__main__":
    unittest.main()
