"""Learning Orchestrator — the closed loop (CONCEPT_LONG.md §5).

1. QUESTION    generate a falsifiable question about the task
2. HYPOTHESIS  form a testable answer
3. RETRIEVAL   look up question + answer + approach in Q-Mem
4. TEST        verifier checks against reality
5. CORRECT     on red: correct incrementally until green
6. REFRAME     on total failure: change the question, do not repeat
7. CONSOLIDATE on green: store question + answer + approach as durable memory
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from consolidation import Consolidator
from memory import QEntry, QuestionMemory, count_tests, make_canonical, new_id, spec_hash
from reframe import ReframeOperator
from retrieval import Retriever
from verifier import VerifyResult, Verifier


@dataclass
class LoopResult:
    task: str
    question: str
    canonical: str
    hypothesis: str
    answer: str
    approach: list[str]
    status: str  # confirmed | rejected | untested
    n_attempts: int
    reframed: bool
    verify_result: VerifyResult | None = None
    from_memory: bool = False
    latency_s: float = 0.0
    # How memory contributed: "" (not at all), "cache" (stored answer returned
    # unverified), "replay" (stored code re-verified under the identical spec),
    # "transfer" (a retrieved entry guided a regeneration for a different spec).
    # Only "cache"/"replay" reuse a stored artifact; "transfer" is regeneration.
    memory_mode: str = ""


class Orchestrator:
    def __init__(
        self,
        data_dir: str | Path = "data",
        workspace: str | Path = ".",
        max_corrections: int = 3,
        max_reframes: int = 2,
        verify_memory_hits: bool = False,
        use_embeddings: bool = True,
        reasoner: Callable[[str, dict], dict[str, Any]] | None = None,
        escalate_reasoner: Callable[[str, dict], dict[str, Any]] | None = None,
        target_file: str | Path | None = None,
        esc_max_corrections: int = 2,
        canonicalizer: Callable[[str], str] | None = None,
        test_content: str = "",
        decay: bool = True,
        use_negatives: bool = True,
        use_router: bool = False,
        trust_exit_code: bool = False,
        guard: bool = True,
    ):
        self.data_dir = Path(data_dir)
        self.workspace = Path(workspace).resolve()
        self.target_file = Path(target_file).resolve() if target_file else None
        self.esc_max_corrections = esc_max_corrections
        self.canonicalizer = canonicalizer
        self.test_content = test_content
        self.use_decay = decay
        self.use_negatives = use_negatives
        self.use_router = use_router
        self.max_corrections = max_corrections
        self.max_reframes = max_reframes
        self.verify_memory_hits = verify_memory_hits
        self.guard = guard
        self.spec_h = spec_hash(test_content) if test_content else ""
        self.expected_tests = count_tests(test_content) if test_content else 0

        self.memory = QuestionMemory(data_dir)
        self.retriever = Retriever(
            self.memory,
            use_embeddings=use_embeddings,
            use_router=use_router,
            route_threshold=0.55,
        )
        self.verifier = Verifier(cwd=self.workspace, trust_exit_code=trust_exit_code)
        self.reframer = ReframeOperator()
        self.consolidator = Consolidator(self.memory, embedder=self.retriever.embedder)

        self.reasoner = reasoner or self._default_reasoner
        self.escalate_reasoner = escalate_reasoner
        self.history: list[LoopResult] = []

    # ---------------------------------------------------------------- main loop

    def solve(self, task: str) -> LoopResult:
        t0 = time.time()
        print(f"[orchestrator] task: {task}")

        # 1. QUESTION & initial context
        context = self._build_context(task)
        gen = self.reasoner(task, context)
        question = gen["question"]
        # Canonical building-block key: prefer the model's normalization
        # (CONCEPT_LONG §4.1: canonicalization IS the retrieval step).
        canonical = gen.get("canonical") or make_canonical(question)
        hypothesis = gen.get("hypothesis", "")
        answer = gen.get("answer", "")
        approach = gen.get("approach", [])
        tests = gen.get("tests", [])

        print(f"[orchestrator] question: {question}")
        print(f"[orchestrator] canonical: {canonical}")

        # 3. RETRIEVAL — seen before?
        #    Fast path: canonical building-block key from the test spec. The same
        #    test BODY under a different function name maps to the same key
        #    (CONCEPT_LONG §4.1: canonicalization is the retrieval step).
        cached = None
        model_canon = ""
        spec_h = self.spec_h
        if self.canonicalizer is not None and self.test_content:
            model_canon = self.canonicalizer(self.test_content)
        # Exact spec-body hit FIRST: the coarse canonical conflates semantic
        # inversions (lru/mru both `cache-eviction`), so the machine could never
        # reuse its own mru solution. spec_hash keeps each spec self-retrievable.
        if spec_h:
            exact = self.memory.by_spec_hash(spec_h)
            if exact is not None and exact.status == "confirmed":
                cached = exact
                print(f"[orchestrator] spec-hash hit: {cached.id}")
        if cached is None and model_canon:
            spec_hit = self.retriever.best_canonical(model_canon)
            if spec_hit is not None and spec_hit.status == "confirmed":
                cached = spec_hit
                print(f"[orchestrator] spec-key hit: {cached.id} (canonical-key={model_canon})")
        if cached is None:
            cached = self.retriever.best(question)
        if cached is not None and cached.status == "confirmed":
            print(f"[orchestrator] memory hit: {cached.id} (n_confirmed={cached.n_confirmed})")
            if not self.verify_memory_hits:
                # Unverified cache path: still deliver the stored artifact.
                self._write_code(cached.code)
                cached.touch()
                self.memory._rewrite()
                res = LoopResult(
                    task=task,
                    question=cached.question,
                    canonical=cached.canonical,
                    hypothesis=cached.hypothesis,
                    answer=cached.answer,
                    approach=cached.approach,
                    status="confirmed",
                    n_attempts=0,
                    reframed=False,
                    verify_result=None,
                    from_memory=True,
                    latency_s=round(time.time() - t0, 3),
                    memory_mode="cache",
                )
                self._log_inference(res)
                self.history.append(res)
                return res

            # Proof Thesis (CONCEPT_LONG §5 step 4): a memory hit is a hypothesis,
            # not a fact. Write the stored artifact and verify it against reality.
            # Exact replay is only valid when the current test suite defines the
            # same spec as the stored one; otherwise the LLM must re-generate code
            # guided by the stored approach (the transferable part, §4.3).
            # Same spec = same test BODY (spec_hash), not the same file name: a
            # changed test file under the old name is a different spec.
            same_spec = bool(spec_h and cached.spec_hash == spec_h)
            legacy_same_file = (not cached.spec_hash
                                and _test_file(cached.tests) is not None
                                and _test_file(cached.tests) == _test_file(tests))
            replay_ok = bool(cached.code and tests and (same_spec or legacy_same_file))
            if replay_ok:
                self._write_code(cached.code)
                vr = self._run_tests(tests)
            else:
                # No stored artifact: let the reasoner regenerate from memory, then test.
                gen = self.reasoner(task, {**context, "memory_hits": [{
                    "question": cached.question,
                    "hypothesis": cached.hypothesis,
                    "answer": cached.answer,
                    "approach": cached.approach,
                    "status": cached.status,
                }]})
                vr = self._run_tests(gen.get("tests", tests))
            if vr.ok:
                if replay_ok:
                    # Same spec replayed: strengthen the stored building block
                    # and pin its canonical to the spec key for future exact hits.
                    self.memory.pin(cached.id, canonical=model_canon, spec_hash=spec_h)
                    self.memory.confirm(cached.id, n=1)
                    self._capture_code(cached.id)
                    self.retriever.refresh()
                    res = LoopResult(
                        task=task,
                        question=cached.question,
                        canonical=cached.canonical,
                        hypothesis=cached.hypothesis,
                        answer=cached.answer,
                        approach=cached.approach,
                        status="confirmed",
                        n_attempts=1,
                        reframed=False,
                        verify_result=vr,
                        from_memory=True,
                        latency_s=round(time.time() - t0, 3),
                        memory_mode="replay",
                    )
                    self._log_inference(res)
                    self.history.append(res)
                    return res
                # Transfer hit under a DIFFERENT spec: the regenerated solution
                # belongs to THIS task's own building block. Credit it honestly
                # as a fresh entry, never the cached one (evidence per block).
                t_entry = QEntry(
                    id=new_id(),
                    spec_hash=spec_h,
                    question=gen.get("question", question),
                    canonical=model_canon or gen.get("canonical") or make_canonical(gen.get("question", question)),
                    hypothesis=gen.get("hypothesis", ""),
                    answer=gen.get("answer", ""),
                    approach=gen.get("approach", []),
                    tests=tests,
                    verifier=tests[0] if tests else "",
                    status="confirmed",
                    n_confirmed=1,
                    source="transfer",
                    store="trace",
                )
                if not model_canon:
                    t_entry.canonical = self.consolidator.assign_canonical(t_entry)
                self.memory.add(t_entry)
                self._capture_code(t_entry.id)
                self.retriever.refresh()
                print(f"[orchestrator] transfer solved -> new entry {t_entry.id}")
                res = LoopResult(
                    task=task,
                    question=t_entry.question,
                    canonical=t_entry.canonical,
                    hypothesis=t_entry.hypothesis,
                    answer=t_entry.answer,
                    approach=t_entry.approach,
                    status="confirmed",
                    n_attempts=1,
                    reframed=False,
                    verify_result=vr,
                    from_memory=True,
                    latency_s=round(time.time() - t0, 3),
                    memory_mode="transfer",
                )
                self._log_inference(res)
                self.history.append(res)
                return res
            else:
                # Only burden the stored entry if we replayed its exact spec
                # (same test file). A TRANSFER hit against a different spec is
                # not evidence against the stored building block; it simply
                # needs its own new entry (accumulation, CONCEPT_LONG §5.2).
                if replay_ok and same_spec:
                    print(f"[orchestrator] memory replay failed verification -> burdening {cached.id}")
                    self.memory.reject(cached.id, n=1)
                    self.retriever.refresh()
                else:
                    # Transfer (or legacy entry without spec hash): not evidence
                    # against the stored block.
                    print(f"[orchestrator] transfer hit {cached.id} did not verify -> fresh entry")
                    # Fall through: the normal loop will store a NEW building
                    # block entry for this (different) task.

        # 2+4+5. HYPOTHESIS → TEST → CORRECT loop
        n_corrections = 0
        n_reframes = 0
        current_question = question
        current_hypothesis = hypothesis
        current_answer = answer
        current_approach = approach
        current_tests = tests
        verify_result: VerifyResult | None = None

        while True:
            # 4. TEST
            print(f"[orchestrator] verifying (attempt {n_corrections + 1})...")
            verify_result = self._run_tests(current_tests)
            print(
                f"[orchestrator] verify: {'GREEN' if verify_result.ok else 'RED'} "
                f"({verify_result.passed}/{verify_result.total} passed)"
            )

            if verify_result.ok:
                # 7. CONSOLIDATE — store as durable memory
                entry = QEntry(
                    id=new_id(),
                    spec_hash=spec_h,
                    question=current_question,
                    canonical=model_canon or canonical,
                    hypothesis=current_hypothesis,
                    answer=current_answer,
                    approach=current_approach,
                    tests=current_tests,
                    verifier=current_tests[0] if current_tests else "",
                    status="confirmed",
                    n_confirmed=1,
                    source="loop",
                    store="trace",
                )
                if not model_canon:
                    entry.canonical = self.consolidator.assign_canonical(entry)
                self.memory.add(entry)
                self._capture_code(entry.id)
                self.retriever.refresh()
                if self.use_decay:
                    self.consolidator.run()

                print(f"[orchestrator] CONFIRMED: {entry.id} (canonical={entry.canonical})")
                res = LoopResult(
                    task=task,
                    question=current_question,
                    canonical=entry.canonical,
                    hypothesis=current_hypothesis,
                    answer=current_answer,
                    approach=current_approach,
                    status="confirmed",
                    n_attempts=n_corrections + 1,
                    reframed=n_reframes > 0,
                    verify_result=verify_result,
                    latency_s=round(time.time() - t0, 3),
                )
                self._log_inference(res)
                self.history.append(res)
                return res

            # RED — try to correct
            n_corrections += 1
            if n_corrections < self.max_corrections:
                print(f"[orchestrator] correcting ({n_corrections}/{self.max_corrections})...")
                gen = self.reasoner(
                    task,
                    {
                        "question": current_question,
                        "hypothesis": current_hypothesis,
                        "error": verify_result.output,
                        "previous_attempts": n_corrections,
                        "expert": getattr(self, "_expert", None),
                        "negatives": self._negatives(current_question),
                    },
                )
                current_hypothesis = gen.get("hypothesis", current_hypothesis)
                current_answer = gen.get("answer", current_answer)
                current_approach = gen.get("approach", current_approach)
                current_tests = gen.get("tests", current_tests)
                continue

            # Max corrections reached — try reframe
            if n_reframes < self.max_reframes:
                print(f"[orchestrator] stuck after {n_corrections} corrections -> reframing")
                # Specialist priors must fail in a hard way: on reframe, the
                # expert background is dropped so it cannot keep reinforcing the
                # refuted assumption (observed with LRU prior vs MRU inversion).
                self._expert = None
                plan = self.reframer.reframe(
                    question=current_question,
                    hypothesis=current_hypothesis,
                    failure_reason=verify_result.output,
                    memory=self.memory,
                    spec_hash=spec_h,
                )
                print(f"[orchestrator] reframe axis: {plan.axis}")
                print(f"[orchestrator] new question: {plan.new_question}")

                current_question = plan.new_question
                n_corrections = 0
                n_reframes += 1
                # Ask reasoner with the reframed question + negative archive
                gen = self.reasoner(
                    task,
                    {
                        "question": current_question,
                        "reframed_from": plan.axis,
                        "expert": getattr(self, "_expert", None),
                        "error": verify_result.output,
                        "negatives": self._negatives(plan.new_question, question),
                    },
                )
                current_hypothesis = gen.get("hypothesis", "")
                current_answer = gen.get("answer", "")
                current_approach = gen.get("approach", [])
                current_tests = gen.get("tests", current_tests)
                continue

            # Total failure on primary reasoner -> try escalation if configured
            if self.escalate_reasoner is not None:
                print("[orchestrator] escalating to specialist/teacher model...")
                esc_q = current_question
                esc_hyp = current_hypothesis
                esc_answer = current_answer
                esc_approach = current_approach
                esc_tests = current_tests
                esc_vr: VerifyResult | None = None
                esc_err = verify_result.output if verify_result else ""
                # The teacher gets the same learning loop, with a stronger prior
                # (deterministic low temperature), plus error feedback after RED.
                for esc_attempt in range(self.esc_max_corrections):
                    esc_gen = self.escalate_reasoner(
                        task,
                        {
                            "question": esc_q if esc_attempt == 0 else esc_gen.get("question", esc_q),
                            "hypothesis": esc_hyp,
                            "expert": getattr(self, "_expert", None),
                            "error": esc_err,
                            "negatives": self._negatives(esc_q, question),
                        },
                    )
                    esc_tests = esc_gen.get("tests", current_tests)
                    esc_vr = self._run_tests(esc_tests)
                    print(
                        f"[orchestrator] escalated verify ({esc_attempt + 1}): "
                        f"{'GREEN' if esc_vr.ok else 'RED'} "
                        f"({esc_vr.passed}/{esc_vr.total} passed)"
                    )
                    if esc_vr.ok:
                        break
                    # A refuted teacher hypothesis is evidence too (These 4).
                    self.memory.add_negative(
                        question=esc_gen.get("question", esc_q),
                        hypothesis=esc_gen.get("hypothesis", ""),
                        reason=esc_vr.output, spec_hash=spec_h)
                    esc_err = esc_vr.output
                    esc_q = esc_gen.get("question", esc_q)
                    esc_hyp = esc_gen.get("hypothesis", esc_hyp)
                    esc_answer = esc_gen.get("answer", esc_answer)
                    esc_approach = esc_gen.get("approach", esc_approach)
                if esc_vr is not None and esc_vr.ok:
                    esc_q = esc_gen.get("question", current_question)
                    entry = QEntry(
                        id=new_id(),
                        spec_hash=spec_h,
                        question=esc_q,
                        canonical=model_canon or make_canonical(esc_q),
                        hypothesis=esc_gen.get("hypothesis", ""),
                        answer=esc_gen.get("answer", ""),
                        approach=esc_gen.get("approach", []),
                        tests=esc_tests,
                        verifier=esc_tests[0] if esc_tests else "",
                        status="confirmed",
                        n_confirmed=1,
                        source="escalated",
                        store="trace",
                    )
                    if not model_canon:
                        entry.canonical = self.consolidator.assign_canonical(entry)
                    self.memory.add(entry)
                    self._capture_code(entry.id)
                    self.retriever.refresh()
                    if self.use_decay:
                        self.consolidator.run()
                    print(f"[orchestrator] CONFIRMED via escalation: {entry.id}")
                    res = LoopResult(
                        task=task,
                        question=esc_q,
                        canonical=entry.canonical,
                        hypothesis=entry.hypothesis,
                        answer=entry.answer,
                        approach=entry.approach,
                        status="confirmed",
                        n_attempts=n_corrections + 1,
                        reframed=n_reframes > 0,
                        verify_result=esc_vr,
                        latency_s=round(time.time() - t0, 3),
                    )
                    self._log_inference(res)
                    self.history.append(res)
                    return res

            # Total failure — store as rejected
            print(
                f"[orchestrator] REJECTED: could not solve after "
                f"{n_corrections} corrections + {n_reframes} reframes"
            )
            # One rejected entry PER SPEC accumulates n_rejected, so repeated
            # failure on the same block reaches the forgetting threshold
            # (These 3) instead of spawning a fresh n_rejected=1 entry each run.
            entry = self.memory.rejected_by_spec(spec_h)
            if entry is not None:
                entry.question = current_question
                entry.hypothesis = current_hypothesis
                entry.answer = current_answer
                entry.approach = current_approach
                self.memory.reject(entry.id, n=1)
            else:
                entry = QEntry(
                    id=new_id(),
                    spec_hash=spec_h,
                    question=current_question,
                    canonical=model_canon or make_canonical(current_question),
                    hypothesis=current_hypothesis,
                    answer=current_answer,
                    approach=current_approach,
                    tests=current_tests,
                    status="rejected",
                    n_rejected=1,
                    source="loop",
                )
                if not model_canon:
                    entry.canonical = self.consolidator.assign_canonical(entry)
                self.memory.add(entry)
            self.memory.add_negative(
                question=current_question,
                hypothesis=current_hypothesis,
                reason=verify_result.output if verify_result else "unknown",
                parent_id=None,
                spec_hash=spec_h,
            )
            self.retriever.refresh()

            res = LoopResult(
                task=task,
                question=current_question,
                canonical=entry.canonical,
                hypothesis=current_hypothesis,
                answer=current_answer,
                approach=current_approach,
                status="rejected",
                n_attempts=n_corrections + 1,
                reframed=n_reframes > 0,
                verify_result=verify_result,
                latency_s=round(time.time() - t0, 3),
            )
            self._log_inference(res)
            self.history.append(res)
            return res

    # ---------------------------------------------------------------- helpers

    def _write_code(self, code: str) -> None:
        """Write a stored verified artifact to the target file."""
        if not code or not self.target_file:
            return
        self.target_file.write_text(code, encoding="utf-8")

    def _capture_code(self, entry_id: str | None = None) -> None:
        """Store the current target file as the verified artifact payload."""
        if not self.target_file or not self.target_file.exists():
            return
        try:
            code = self.target_file.read_text(encoding="utf-8")
        except OSError:
            return
        if entry_id is not None:
            entry = self.memory.get(entry_id)
            if entry is not None:
                entry.code = code
                self.memory._rewrite()

    def _negatives(self, *questions: str) -> list[dict[str, Any]]:
        """Refuted hypotheses for these questions or this task's spec (deduplicated)."""
        if not self.use_negatives:
            return []
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for q in questions:
            for rec in self.memory.negatives_for(q, spec_hash=self.spec_h):
                if rec.get("id") not in seen:
                    seen.add(rec.get("id"))
                    out.append(rec)
        return out

    def _run_tests(self, tests: list[str]) -> VerifyResult:
        if not tests:
            return VerifyResult(
                ok=False, passed=0, failed=0, total=0,
                output="no tests provided",
                command="", duration=0.0, returncode=-2,
            )
        cmd = " && ".join(tests)
        guard_files = [self.target_file] if (self.guard and self.target_file) else None
        return self.verifier.run(cmd, expected_tests=self.expected_tests,
                                 guard_files=guard_files)

    def _log_inference(self, result: LoopResult, raw_gen_error: str = "") -> None:
        """Append one inference record to data/inference_log.jsonl (§9)."""
        try:
            record = {
                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "task": result.task,
                "question": result.question,
                "status": result.status,
                "n_attempts": result.n_attempts,
                "reframed": result.reframed,
                "from_memory": result.from_memory,
                "memory_mode": result.memory_mode,
                "tests_passed": result.verify_result.passed if result.verify_result else 0,
                "tests_total": result.verify_result.total if result.verify_result else 0,
                "latency_s": result.latency_s,
                "raw_gen_error": raw_gen_error[:200],
            }
        except Exception:  # noqa: BLE001
            return
        try:
            log_path = self.data_dir / "inference_log.jsonl"
            with log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _build_context(self, task: str) -> dict[str, Any]:
        candidates = self.retriever.retrieve(task, top_k=3)
        negatives = self._negatives(task)
        # §6.2 specialist: let the theme router pick an expert prior for the task.
        self._expert = None
        if self.retriever.router is not None:
            theme, conf = self.retriever.router.route(task)
            if theme is not None:
                ids = self.retriever.router.members_for(theme)
                leader = None
                for e in self.memory._index.values():
                    if e.id in ids and e.status == "confirmed":
                        if leader is None or e.n_confirmed > leader.n_confirmed:
                            leader = e
                if leader is not None:
                    self._expert = {"canonical": leader.canonical, "approach": leader.approach}
        return {
            "task": task,
            "test_content": self.test_content,
            "expert": self._expert,
            "memory_hits": [
                {
                    "question": e.question,
                    "hypothesis": e.hypothesis,
                    "answer": e.answer,
                    "approach": e.approach,
                    "status": e.status,
                    "n_confirmed": e.n_confirmed,
                }
                for e in candidates
            ],
            "negatives": negatives,
        }

    def _default_reasoner(
        self, task: str, context: dict[str, Any]
    ) -> dict[str, Any]:
        return {
            "question": f"How do I implement: {task}?",
            "hypothesis": "Implement the function directly and test it.",
            "answer": "See approach.",
            "approach": [
                "1. Write the implementation",
                "2. Run the tests",
                "3. Fix failures until green",
            ],
            "tests": ["python3 -m unittest -v"],
        }

    def stats(self) -> dict[str, Any]:
        confirmed = sum(1 for r in self.history if r.status == "confirmed")
        pass_at_1 = sum(
            1 for r in self.history if r.status == "confirmed" and r.n_attempts <= 1
        )
        reframed = sum(1 for r in self.history if r.reframed)
        hits = sum(1 for r in self.history if r.from_memory)
        reuse = sum(1 for r in self.history if r.memory_mode in ("cache", "replay"))
        n = len(self.history)
        return {
            "memory": self.memory.stats(),
            "loops_run": n,
            "pass_rate": round(confirmed / n, 3) if n else 0.0,
            "pass_at_1": round(pass_at_1 / n, 3) if n else 0.0,
            "reframe_rate": round(reframed / n, 3) if n else 0.0,
            "memory_hit_rate": round(hits / n, 3) if n else 0.0,
            "artifact_reuse_rate": round(reuse / n, 3) if n else 0.0,
        }


def _test_file(cmds: list[str] | None) -> str | None:
    """First `*.py` named in a list of test commands (legacy spec identity)."""
    import re
    for cmd in cmds or []:
        m = re.search(r"(\w+\.py)\b", cmd)
        if m:
            return m.group(1)
    return None


def save_result(result: LoopResult, path: str | Path = "data/results.jsonl") -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    record = asdict(result)
    if result.verify_result is not None:
        record["verify_result"] = result.verify_result.to_dict()
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
