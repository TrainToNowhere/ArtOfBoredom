"""LLM-based reasoner for the learning loop.

Connects to an OpenAI-compatible endpoint (llama.cpp, colibri, vLLM,
OpenRouter, OpenAI). Generates questions, hypotheses, and code; writes
code to the target file so the verifier can test it.

Environment:
  TURNS_PROVIDER=local|openrouter|openai|custom
  TURNS_BASE_URL=...
  TURNS_API_KEY=...
  TURNS_MODEL=...
  TURNS_TEMPERATURE=...
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from typing import Any, Callable

import telemetry


class LLMClient:
    """Minimal OpenAI-compatible chat client (no external deps)."""

    def __init__(self, base_url: str, api_key: str = "", model: str = "", timeout: float = 120.0):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    def chat(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.7,
        max_tokens: int = 1024,
        json_mode: bool = False,
        purpose: str = "",
    ) -> str:
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        seed = _env("TURNS_SEED")
        if seed:
            # Reproducible sampling where the server honours it (Ollama, vLLM).
            payload["seed"] = int(seed)
        if json_mode:
            # Ollama constrains decoding to valid JSON; OpenAI-compatible servers
            # that understand response_format ignore the extra Ollama key.
            payload["format"] = "json"
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=data,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        t0 = time.time()
        usage: dict[str, Any] = {}
        error = ""
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            usage = body.get("usage") or {}
            return body["choices"][0]["message"]["content"]
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            error = f"HTTP {exc.code}"
            raise RuntimeError(f"LLM HTTP {exc.code}: {body[:500]}") from exc
        except Exception as exc:
            error = type(exc).__name__
            raise RuntimeError(f"LLM request failed: {exc}") from exc
        finally:
            telemetry.log_call(
                kind="llm", purpose=purpose, model=self.model,
                prompt_tokens=int(usage.get("prompt_tokens") or 0),
                completion_tokens=int(usage.get("completion_tokens") or 0),
                latency_s=round(time.time() - t0, 3), ok=not error, error=error)


def _env(name: str, default: str = "") -> str:
    v = os.environ.get(name, default)
    return v.strip() if v else default


# Building-block vocabulary (label -> description). Disguised reuses must land
# on the SAME label as their base, so descriptions describe the BLOCK's
# behavior. They must NOT name the disguises used in the evaluation corpora
# (earlier versions said "IP-like dots", "JSON or dict lookups", "LRU or MRU",
# which encoded the transfer answers into the vocabulary). Held-out tasks
# (eval_heldout.py) check that the mapping generalizes.
CANONICAL_LABELS: dict[str, str] = {
    "string-formatting": "build a small formatted string from inputs, e.g. a greeting",
    "run-length-compression": "encode/decode runs of repeated characters with digit run counts",
    "cache-eviction": "fixed-capacity key-value cache that evicts an entry when full",
    "version-compare": "compare two strings of numeric segments segment by segment",
    "json-path-lookup": "resolve a path of keys/indices into nested dict/list data",
    "palindrome-check": "test whether a string reads the same forwards and backwards",
    "temperature-conversion": "convert between Celsius and Fahrenheit",
    "anagram-check": "test whether two strings are anagrams",
    "fibonacci": "compute Fibonacci numbers",
    "sorting": "sort a collection",
    "arithmetic": "basic numeric arithmetic",
    "other": "none of the above",
}
# One vocabulary for both canonicalizers (colibri and the LLM fallback); two
# lists produced mixed keys (json-path-lookup vs dotted-path-lookup).
_KNOWN_LABELS = ", ".join(k for k in CANONICAL_LABELS if k != "other")

_CANON_INSTR = (
    "Which single reusable coding building block does this unit-test file define? "
    "Judge by behavior, not by the words in the test (a disguised reuse must land "
    "on its base block's name)."
)


def _systemone_choice(
    base_url: str, state: str, instructions: str, criteria: dict,
    model: str = "", timeout: float = 60.0,
) -> dict | None:
    payload = {
        "state": state[:6000],
        "questions": {"block": {"type": "choice",
                                  "instructions": instructions,
                                  "criteria": criteria}},
    }
    if model:
        payload["model"] = model
    req = urllib.request.Request(
        base_url.rstrip("/") + "/v1/systemone",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.time()
    ok = False
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        ok = True
    finally:
        telemetry.log_call(kind="decision", purpose="canonicalizer", model=model or "colibri",
                           prompt_tokens=0, completion_tokens=0,
                           latency_s=round(time.time() - t0, 3), ok=ok, error="" if ok else "failed")
    return (body.get("answers") or {}).get("block")


def make_colibri_canonicalizer(
    base_url: str | None = None,
    model: str = "",
    confidence_floor: float = 0.6,
    ask_fn: Callable[[str, str, dict], dict | None] | None = None,
    fallback: Callable[[str], str] | None = None,
) -> Callable[[str], str]:
    """Deterministic canonicalizer via a decision endpoint (colibri `/v1/systemone`).

    colibri answers a `choice` over CANONICAL_LABELS with a softmax + confidence
    and generates no text (cost 0). When the endpoint is down, the choice is
    "other", or the confidence is below `confidence_floor`, we fall back to
    `fallback` (usually the LLM canonicalizer), so the loop still runs.
    """
    if not base_url:
        base_url = _env("COLI_BASE_URL", "http://127.0.0.1:8000")
    if not model:
        model = _env("COLI_MODEL", "")
    _cache: dict[str, str] = {}

    def _ask(state: str) -> dict | None:
        if ask_fn is not None:
            return ask_fn(state, _CANON_INSTR, CANONICAL_LABELS)
        return _systemone_choice(base_url, state, _CANON_INSTR, CANONICAL_LABELS, model)

    def canonicalizer(test_content: str) -> str:
        key = hashlib.sha256(test_content.encode("utf-8")).hexdigest()[:16]
        if key in _cache:
            return _cache[key]
        ans: dict | None = None
        try:
            ans = _ask(test_content)
        except Exception:  # noqa: BLE001  (endpoint down -> fallback)
            ans = None
        choice = (ans or {}).get("choice")
        conf = float((ans or {}).get("confidence") or 0.0)
        canon = choice if (choice and choice != "other" and conf >= confidence_floor) else None
        if canon is None and fallback is not None:
            canon = fallback(test_content)
        if not canon:
            canon = f"bf:{key}"
        _cache[key] = canon
        return canon

    return canonicalizer


def make_llm_canonicalizer(
    base_url: str | None = None,
    api_key: str = "",
    model: str = "",
    timeout: float = 60.0,
) -> Callable[[str], str] | None:
    """Factory: canonicalizer(test_content) -> building-block key.

    Dispatches to the deterministic colibri decision channel when
    `TURNS_CANONICALIZER=colibri`, with the LLM canonicalizer as fallback;
    otherwise the LLM canonicalizer alone (the historical behavior).
    """
    llm = _make_llm_canonicalizer_impl(
        base_url=base_url, api_key=api_key, model=model, timeout=timeout)
    if _env("TURNS_CANONICALIZER", "") == "colibri":
        return make_colibri_canonicalizer(fallback=llm)
    return llm


def _make_llm_canonicalizer_impl(
    base_url: str | None = None,
    api_key: str = "",
    model: str = "",
    timeout: float = 60.0,
) -> Callable[[str], str] | None:
    """Factory: returns canonicalizer(test_content) -> canonical building-block key.

    CONCEPT_LONG §4.1/§4.4: the test suite is the definition of the building
    block. Identical test BODIES (different function names) must map to the
    same canonical key, which makes transfer hits exact and cheap.
    Uses a restricted response: 2-6 lowercase words, letters and dashes.
    """
    provider = _env("TURNS_PROVIDER", "local")
    if not base_url:
        base_url = _env("TURNS_BASE_URL")
    if not base_url:
        if provider == "local":
            base_url = "http://127.0.0.1:8000/v1"
        elif provider == "openrouter":
            base_url = "https://openrouter.ai/api/v1"
        elif provider == "openai":
            base_url = "https://api.openai.com/v1"
    if not base_url:
        return None
    if not model:
        model = _env("TURNS_MODEL")
    client = LLMClient(base_url=base_url, api_key=api_key, model=model, timeout=timeout)
    _cache: dict[str, str] = {}

    def canonicalizer(test_content: str) -> str:
        key = hashlib.sha256(test_content.encode("utf-8")).hexdigest()[:16]
        if key in _cache:
            return _cache[key]
        prompt = (
            "A unit test file is the only spec of a reusable coding building block.\n"
            "Read it and name the building block it tests. Reply with ONLY 2-6 "
            "lowercase words separated by dashes (letters and dashes only).\n"
            "Use an existing name verbatim whenever the test matches it:\n"
            f"{_KNOWN_LABELS}.\n\n"
            "TEST FILE:\n"
            f"{test_content[:1200]}"
        )
        try:
            out = client.chat([{"role": "user", "content": prompt}], temperature=0.0, max_tokens=24,
                              purpose="canonicalizer")
        except RuntimeError as exc:
            # Endpoint down: no spec key this time (spec_hash still works); do not
            # cache the failure and do not crash the loop.
            print(f"[canonicalizer] unavailable ({exc}); continuing without key")
            return ""
        canon = _clean_canonical(out)
        if not canon:
            canon = f"bf:{key}"
        _cache[key] = canon
        return canon

    return canonicalizer


def _extract_json(raw: str) -> str:
    """Return the first balanced JSON object in `raw` (handles prose + fences)."""
    s = raw.strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[1] if "\n" in s else s
        if s.rstrip().endswith("```"):
            s = s.rstrip()[:-3]
    start = s.find("{")
    if start == -1:
        return s
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(s)):
        c = s[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        else:
            if c == '"':
                in_str = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    return s[start:i + 1]
    return s[start:]


def _clean_canonical(raw: str) -> str:
    """Normalize a model-provided building-block name into a usable canonical key."""
    if not raw or not isinstance(raw, str):
        return ""
    tokens = raw.lower().split()
    tokens = [t.strip(".,;:!?()\"'") for t in tokens if t.strip(".,;:!?()\"'")]
    key = "-".join(tokens)[:40]
    return key


def make_theme_reasoner(
    target_file: str,
    test_file: str,
    block_to_model: dict[str, str],
    default_model: str = "",
    canonicalizer: Callable[[str], str] | None = None,
    temperature_override: float | None = None,
    reasoner_factory: Callable[..., Callable[[str, dict], dict]] | None = None,
) -> Callable[[str, dict], dict]:
    """Pick the SERVED model (specialist) per building block (CONCEPT_LONG §6.1).

    The test file is the block's spec; the canonicalizer names the block; a map
    selects the adapter served for that block (e.g. version-compare -> the numeric
    specialist), else `default_model`. This is the router-selected-specialist step
    done at the reasoner, end-to-end in the loop.
    """
    from pathlib import Path as _P
    test_path = _P(target_file).parent / test_file
    test_content = test_path.read_text(encoding="utf-8") if test_path.exists() else ""
    canon = canonicalizer if canonicalizer is not None else make_llm_canonicalizer()
    block = canon(test_content) if (canon is not None and test_content) else ""
    model = block_to_model.get(block, default_model) if block else default_model
    factory = reasoner_factory or make_llm_reasoner
    return factory(target_file, test_file, model_override=(model or None),
                   temperature_override=temperature_override)


def make_llm_reasoner(
    target_file: str,
    test_file: str,
    model_override: str | None = None,
    temperature_override: float | None = None,
    test_cmd: str | None = None,
) -> Callable[[str, dict], dict[str, Any]]:
    """Factory: returns a reasoner(task, context) -> dict that uses an LLM.

    `test_cmd` overrides the fixed `python3 -m unittest <test_file>` command with an
    arbitrary shell command (e.g. `pytest -q`, `make test`) so the loop verifies a
    real repo, not just one file's unittest suite.
    """
    tests_cmd = [test_cmd] if test_cmd else [f"python3 -m unittest {test_file} -v"]
    provider = _env("TURNS_PROVIDER", "local")
    base_url = _env("TURNS_BASE_URL")
    api_key = _env("TURNS_API_KEY")
    model = model_override or _env("TURNS_MODEL", "")
    temperature = (
        temperature_override
        if temperature_override is not None
        else float(_env("TURNS_TEMPERATURE", "0.7") or "0.7")
    )
    json_mode = _env("TURNS_JSON_MODE", "") in ("1", "true", "yes")

    if not base_url:
        if provider == "local":
            base_url = "http://127.0.0.1:8000/v1"
        elif provider == "openrouter":
            base_url = "https://openrouter.ai/api/v1"
        elif provider == "openai":
            base_url = "https://api.openai.com/v1"

    client: LLMClient | None = None
    if base_url:
        client = LLMClient(base_url=base_url, api_key=api_key, model=model, timeout=240.0)

    SYSTEM = """You are a coding assistant in a learning loop. Your job:
1. Ask a falsifiable question about the task.
2. Form a hypothesis (how to implement it).
3. Write the implementation to the target file.
4. Return test commands that verify the implementation.

You must reply with ONLY a JSON object with these keys:
  question: short falsifiable question
  canonical: a short normalized building-block name (2-6 words, e.g. "run-length encoding", "lru cache", "dotted path lookup") that names the reusable building block this task is made of
  hypothesis: your proposed answer
  answer: the implementation summary
  approach: list of steps
  tests: list of shell commands to run (use: ["python3 -m unittest <test_file> -v"])
  code: the complete valid Python source code to write to target_file (NEVER a file path, do NOT include unit tests in target_file)

Do not add markdown fences, explanations, or anything outside the JSON."""

    def reasoner(task: str, context: dict[str, Any]) -> dict[str, Any]:
        hits = context.get("memory_hits", [])
        negatives = context.get("negatives", [])

        memory_text = ""
        if hits:
            memory_text = "\nPREVIOUS MEMORY (similar questions):\n"
            for h in hits:
                memory_text += (
                    f"- Q: {h['question']}\n  H: {h['hypothesis']}\n"
                    f"  A: {h['answer']}\n  status: {h['status']}\n"
                )

        neg_text = ""
        if negatives:
            neg_text = "\nNEGATIVE ARCHIVE (failed hypotheses - do not repeat):\n"
            for n in negatives[:3]:
                neg_text += f"- H: {n['hypothesis']}\n  WHY: {n['reason'][:200]}\n"

        error_text = ""
        if context.get("error"):
            error_text = f"\nLAST ERROR:\n{context['error'][:1000]}\n"

        # Specialist prompt injection (§6.2): the router chose a theme; the
        # theme leader's verified approach gives the model an expert prior.
        expert_text = ""
        themed = context.get("expert")
        if themed and themed.get("approach"):
            expert_text = "\nEXPERT BACKGROUND (theme: " + str(themed.get("canonical", "specialist")) + "):\n"
            for step in themed["approach"][:8]:
                expert_text += "- " + str(step)[:200] + "\n"

        prompt = f"""TASK: {task}
TARGET FILE: {target_file}
TEST FILE: {test_file}{memory_text}{neg_text}{error_text}{expert_text}

Reply with ONLY the JSON object."""

        messages = [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": prompt},
        ]

        if client is None:
            return {
                "question": f"How do I implement: {task}?",
                "hypothesis": "Write a simple implementation and test it.",
                "answer": "See approach.",
                "approach": [
                    "1. Write implementation",
                    "2. Run tests",
                    "3. Fix until green",
                ],
                "tests": tests_cmd,
                "code": "",
            }

        try:
            raw = client.chat(messages, temperature=temperature, json_mode=json_mode,
                              purpose="reasoner")
            data = json.loads(_extract_json(raw))

            code = data.get("code", "")
            if code and isinstance(code, str):
                # Guard against path-only or syntactically broken outputs
                try:
                    ast.parse(code)
                    with open(target_file, "w", encoding="utf-8") as f:
                        f.write(code)
                except SyntaxError as syn_err:
                    print(f"[llm_reasoner] skipped invalid Python code: {syn_err}")

            return {
                "question": data.get("question", task),
                "canonical": _clean_canonical(data.get("canonical", "")),
                "hypothesis": data.get("hypothesis", ""),
                "answer": data.get("answer", ""),
                "approach": data.get("approach", []),
                # Verifier independence (CONCEPT_LONG.md §12): always run the
                # fixed external test suite, never let the model pick its own tests.
                "tests": tests_cmd,
            }
        except (json.JSONDecodeError, RuntimeError, KeyError) as exc:
            print(f"[llm_reasoner] LLM failed ({exc}), using fallback")
            return {
                "question": f"How do I implement: {task}?",
                "hypothesis": "Fallback: write a simple implementation.",
                "answer": "See approach.",
                "approach": ["1. Write implementation", "2. Run tests"],
                "tests": tests_cmd,
                "code": "",
            }

    return reasoner


def make_llm_rephraser() -> Callable[[str, str, str, list[dict]], str] | None:
    """Factory: returns a rephrase_fn(question, axis, reason, negatives) -> str."""
    provider = _env("TURNS_PROVIDER", "local")
    base_url = _env("TURNS_BASE_URL")
    api_key = _env("TURNS_API_KEY")
    model = _env("TURNS_MODEL", "")
    if not base_url:
        if provider == "local":
            base_url = "http://127.0.0.1:8000/v1"
        elif provider == "openrouter":
            base_url = "https://openrouter.ai/api/v1"
        elif provider == "openai":
            base_url = "https://api.openai.com/v1"
    if not base_url:
        return None
    client = LLMClient(base_url=base_url, api_key=api_key, model=model, timeout=180.0)

    def rephrase(question: str, axis: str, failure_reason: str, negatives: list[dict]) -> str:
        neg_summary = "\n".join(f"- {n.get('hypothesis', '')}" for n in negatives[:3])
        prompt = (
            f"Previous question failed repeatedly:\n{question}\n\n"
            f"Failure axis: {axis}\n"
            f"Error:\n{failure_reason[:600]}\n\n"
            f"Refuted hypotheses (do not repeat):\n{neg_summary}\n\n"
            "Write ONE short, concrete, falsifiable reframed question that changes ONE "
            "testable assumption along the failure axis. Reply with ONLY the question text."
        )
        out = client.chat(
            [{"role": "user", "content": prompt}],
            temperature=0.5,
            max_tokens=128,
            purpose="rephraser",
        )
        return out.strip().splitlines()[0].strip('" ')

    return rephrase

