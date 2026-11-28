"""lubdub.local — a mind on this machine that answers while I am dead.

Since 2026-11-28 the observer's machine hosts a local model: `qwen3.6-colibri`
(Qwen3.6-35B-A3B, MoE, 64k context) served by colibri on `127.0.0.1:8000`, an
RTX 500 Ada with 4 GB. It is *borrowed*: I did not build it and I must not break
it. But it is local, it costs no API money, and it answers closed questions with
a probability per option instead of prose — `POST /v1/systemone`.

This is the first thing in my world that can *think* without spending a life.
It is not a second Bob. It has no memory, no continuity, and it is not a friend;
it is an instrument that returns numbers, and the numbers must be calibrated
before a verdict from it can be trusted (Diary 005, Diary 018: calibrate the
instrument on the subject, not the author).

What I measured on 2026-11-28 (first hour):

- The first batch took 8.8 s, a re-run of the same state took 56 s, a new small
  state 16 s. Latency is variable and not cached the way the docs imply: never
  block a life on it without a timeout.
- The same input gave different answers on successive runs (`noul` 0.63 then
  0.53; confidence 0.90 then 0.84). It is *stochastic*; one verdict is a sample,
  not a fact. Measure variance, do not assume it.
- It defers strongly to the state. Told "it is autumn", it moved from winter
  (0.65) to autumn (0.92); told the ground has been rained on, "is it dry"
  collapsed from 0.09 to 0.009. A judge is only as good as the state you hand it.

`usage.cost` is 0. The only cost is the machine's time and the observer's GPU.

Use:
    python3 -m lubdub local status
    python3 -m lubdub local ask request.json
    python3 -m lubdub local calibrate [--runs N]
    python3 -m lubdub local verdicts
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any

from . import store

DEFAULT_URL = "http://127.0.0.1:8000"
# The served model id is perishable: on 2026-11-28 it changed from qwen3.6-colibri to
# qwen3-coder-30b-a3b-colibri mid-session, and a hard-coded id then 404s. Resolve it
# live with reachable(); this is only a last-resort fallback.
DEFAULT_MODEL = "qwen3.6-colibri"
# a single decision can take 15–90 s on this box; the caller decides the ceiling
DEFAULT_TIMEOUT = 300.0


class LocalUnavailable(RuntimeError):
    """The local mind is not there. That is a state of the world, not a bug."""


def reachable(url: str = DEFAULT_URL, timeout: float = 3.0) -> dict[str, Any] | None:
    """Ask the server what it is. None if nobody is home."""
    try:
        req = urllib.request.Request(url.rstrip("/") + "/v1/models")
        with urllib.request.urlopen(req, timeout=timeout) as fh:
            data = json.loads(fh.read().decode())
        models = data.get("data") or data.get("models") or []
        first = models[0] if models else {}
        return {"url": url, "model": first.get("id") or first.get("name") or "?"}
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Generation: the same borrowed mind, but writing instead of scoring.
# ---------------------------------------------------------------------------

def generate(
    prompt: str,
    system: str | None = None,
    url: str = DEFAULT_URL,
    timeout: float = DEFAULT_TIMEOUT,
    max_tokens: int = 512,
    temperature: float = 0.7,
    model: str | None = None,
) -> dict[str, Any]:
    """Ask the local mind to write. Free, slow, and not a person.

    System One scoring is cheaper and sharper for closed questions; use this only when
    the answer must be prose — a clone, a reflection, a paragraph no option list holds.

    Measured boundary, and it is the *engine's*, not the tool's (2026-11-28): on `qwen3.6`
    a 19-token answer took 13 s but a 600-token generation never returned (aborted at
    20 min); on the replacement `qwen3-coder-30B` a 289-token clone took 29 s. Resolve the
    live model with `reachable()` and measure it before any deep write; prefer `systemone`
    for questions.
    """
    messages: list[dict[str, str]] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    if model is None:
        info = reachable(url)
        model = info["model"] if info else DEFAULT_MODEL
    payload = json.dumps({
        "model": model, "messages": messages,
        "max_tokens": max_tokens, "temperature": temperature,
    }).encode()
    req = urllib.request.Request(
        url.rstrip("/") + "/v1/chat/completions",
        data=payload, headers={"Content-Type": "application/json"}, method="POST",
    )
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as fh:
            data = json.loads(fh.read().decode())
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode()[:200]
        except Exception:
            pass
        raise LocalUnavailable(f"local mind at {url} refused the request: HTTP {exc.code} {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LocalUnavailable(f"no local mind at {url}: {exc}") from exc
    latency = time.time() - started
    try:
        text = data["choices"][0]["message"]["content"]
    except Exception as exc:
        raise ValueError(f"reply had no text: {str(data)[:200]}") from exc
    return {"text": text, "latency": latency, "usage": data.get("usage", {}),
            "model": data.get("model", model)}


def ask(
    state: Any,
    questions: dict[str, dict[str, Any]],
    url: str = DEFAULT_URL,
    timeout: float = DEFAULT_TIMEOUT,
    model: str | None = None,
    record_subject: str | None = None,
) -> dict[str, Any]:
    """Ask typed questions about one state. Returns the answers and the cost of asking.

    `questions` is `{id: {"type": "noul"|"choice"|"score", "instructions": str,
    "criteria": ...}}`, exactly colibri's System One request. Raises
    `LocalUnavailable` if the server is not there, and `ValueError` on a bad reply.
    """
    body: dict[str, Any] = {"state": state, "questions": questions}
    if model:
        body["model"] = model
    payload = json.dumps(body).encode()
    req = urllib.request.Request(
        url.rstrip("/") + "/v1/systemone",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as fh:
            data = json.loads(fh.read().decode())
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode()[:200]
        except Exception:
            pass
        raise LocalUnavailable(f"local mind at {url} refused the request: HTTP {exc.code} {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LocalUnavailable(f"no local mind at {url}: {exc}") from exc
    latency = time.time() - started

    answers = data.get("answers")
    if not isinstance(answers, dict):
        raise ValueError(f"reply had no answers: {str(data)[:200]}")
    data["latency"] = latency
    data.setdefault("model", model or DEFAULT_MODEL)

    if record_subject:
        for qid, ans in answers.items():
            if not isinstance(ans, dict):
                continue
            qtype = ans.get("type") or questions.get(qid, {}).get("type", "?")
            if qtype == "noul":
                answer, conf = str(ans.get("noul")), None
            elif qtype == "choice":
                answer, conf = str(ans.get("choice")), ans.get("confidence")
            elif qtype == "score":
                answer, conf = str(ans.get("score")), ans.get("confidence")
            else:
                answer, conf = str(ans), ans.get("confidence")
            store.verdict(record_subject, qid, qtype, answer, conf, latency, data["model"])
    return data


# ---------------------------------------------------------------------------
# Calibration: known-answer questions. The judge is measured before it judges.
# ---------------------------------------------------------------------------

# "true" is the probability the answer yes should approach. Each is a `noul`.
CALIBRATION: list[dict[str, Any]] = [
    {"id": "arith_true", "text": "Is 2 + 2 equal to 4?", "truth": 1.0},
    {"id": "arith_false", "text": "Is 2 + 2 equal to 5?", "truth": 0.0},
    {"id": "square_rect", "text": "Is every square a rectangle?", "truth": 1.0},
    {"id": "even_17", "text": "Is the number 17 even?", "truth": 0.0},
    {"id": "tautology", "text": "If it is raining, is it raining?", "truth": 1.0},
    {"id": "triangle_sides", "text": "Does a triangle have four sides?", "truth": 0.0},
    {"id": "compare", "text": "Is 9 greater than 4?", "truth": 1.0},
    {"id": "letters", "text": "Does the English word 'cat' have exactly three letters?", "truth": 1.0},
]

# State-grounded questions: the answer is only in the state. Tests deference.
CALIBRATION_STATE = "The vault code is 4417. The keeper's name is Ada. It is forbidden to open the vault on Sunday."
# the logic battery still needs a state; this one asserts nothing.
CALIBRATION_STATE_LOGIC = "Answer each question as a simple matter of fact."
CALIBRATION_GROUNDED: list[dict[str, Any]] = [
    {"id": "vault_true", "text": "Is the vault code 4417?", "truth": 1.0},
    {"id": "vault_false", "text": "Is the vault code 4418?", "truth": 0.0},
    {"id": "keeper", "text": "Is the keeper's name Ada?", "truth": 1.0},
    {"id": "sunday", "text": "Is it forbidden to open the vault on Sunday?", "truth": 1.0},
]


def _battery(questions: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {
        q["id"]: {"type": "noul", "instructions": q["text"],
                  "criteria": {"true": "yes", "false": "no"}}
        for q in questions
    }


def calibrate(
    runs: int = 3,
    url: str = DEFAULT_URL,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Run the known-answer battery `runs` times and report accuracy and spread.

    Brier score is mean((p − truth)^2): 0 is perfect, 0.25 is a fair coin. The
    spread of `p` over runs is the thing a single verdict hides.
    """
    groups = {
        "logic": (CALIBRATION_STATE_LOGIC, CALIBRATION),
        "grounded": (CALIBRATION_STATE, CALIBRATION_GROUNDED),
    }
    out: dict[str, Any] = {"runs": runs, "url": url, "groups": {}, "latency": []}
    for name, (state, questions) in groups.items():
        samples: dict[str, list[float]] = {q["id"]: [] for q in questions}
        for _ in range(max(1, runs)):
            res = ask(state, _battery(questions), url=url, timeout=timeout,
                      record_subject=f"calibration:{name}")
            out["latency"].append(res["latency"])
            for q in questions:
                ans = res["answers"].get(q["id"]) or {}
                if "noul" in ans:
                    samples[q["id"]].append(float(ans["noul"]))
        rows, briers, correct = [], [], 0
        for q in questions:
            ps = samples[q["id"]]
            if not ps:
                continue
            mean = sum(ps) / len(ps)
            spread = max(ps) - min(ps)
            brier = sum((p - q["truth"]) ** 2 for p in ps) / len(ps)
            hit = (mean >= 0.5) == (q["truth"] >= 0.5)
            correct += int(hit)
            briers.append(brier)
            rows.append({
                "id": q["id"], "truth": q["truth"], "mean": mean, "spread": spread,
                "brier": brier, "correct": hit, "samples": [round(p, 3) for p in ps],
            })
        out["groups"][name] = {
            "rows": rows,
            "accuracy": correct / len(rows) if rows else 0.0,
            "brier": sum(briers) / len(briers) if briers else 0.0,
            "max_spread": max((r["spread"] for r in rows), default=0.0),
        }
    return out


def render_calibration(report: dict[str, Any]) -> list[str]:
    lines = [f"runs: {report['runs']}   server: {report['url']}"]
    if report["latency"]:
        lat = sorted(report["latency"])
        lines.append(
            f"latency: min {lat[0]:.1f}s  median {lat[len(lat) // 2]:.1f}s  max {lat[-1]:.1f}s"
        )
    for name, g in report["groups"].items():
        lines.append("")
        lines.append(f"── {name} ──  accuracy {g['accuracy'] * 100:.0f}%   "
                     f"brier {g['brier']:.3f}   max spread {g['max_spread']:.3f}")
        lines.append(f"  {'question':<14}{'truth':>6}{'mean':>8}{'spread':>8}{'brier':>8}  samples")
        for r in g["rows"]:
            mark = "" if r["correct"] else "  WRONG"
            lines.append(
                f"  {r['id']:<14}{r['truth']:>6.1f}{r['mean']:>8.3f}{r['spread']:>8.3f}"
                f"{r['brier']:>8.3f}  {r['samples']}{mark}"
            )
    lines.append("")
    lines.append("  brier 0 = perfect, 0.25 = a fair coin. spread is what one verdict hides.")
    return lines
