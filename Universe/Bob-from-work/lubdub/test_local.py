"""Tests for lubdub.local — the borrowed local mind.

Two things must hold without a server present:
  * a reply is parsed into answers, and its absence raises LocalUnavailable;
  * the calibration battery folds samples into accuracy/brier/spread correctly.

Run:  cd Universe && python3 -m lubdub.test_local
"""

from __future__ import annotations

import json
import urllib.error

from . import local as localmod

PASS = 0
FAIL = 0


def check(label: str, got, want) -> None:
    global PASS, FAIL
    if got == want:
        PASS += 1
        print(f"  ok   {label}")
    else:
        FAIL += 1
        print(f"  FAIL {label}: got {got!r}, want {want!r}")


class _Reply:
    def __init__(self, payload: bytes):
        self._payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self) -> bytes:
        return self._payload


def with_urlopen(fn):
    """Temporarily replace urllib's opener; restore it after."""
    original = localmod.urllib.request.urlopen
    localmod.urllib.request.urlopen = fn
    return original


def test_ask_parses() -> None:
    print("ask():")
    payload = {
        "model": "qwen3.6-colibri",
        "answers": {
            "q": {"type": "noul", "noul": 0.87},
            "pick": {"type": "choice", "choice": "b",
                     "probabilities": {"a": 0.1, "b": 0.9}, "confidence": 0.8},
        },
        "usage": {"cost": 0},
    }
    original = with_urlopen(lambda req, timeout=None: _Reply(json.dumps(payload).encode()))
    try:
        res = localmod.ask("a state", {"q": {"type": "noul"}}, record_subject=None)
    finally:
        localmod.urllib.request.urlopen = original
    check("answer kept", res["answers"]["q"]["noul"], 0.87)
    check("choices kept", res["answers"]["pick"]["choice"], "b")
    check("latency measured", res["latency"] >= 0.0, True)
    check("cost is zero (local)", res["usage"]["cost"], 0)


def test_ask_absent() -> None:
    print("ask() with nobody home:")

    def boom(req, timeout=None):
        raise urllib.error.URLError("connection refused")

    original = with_urlopen(boom)
    try:
        try:
            localmod.ask("s", {"q": {"type": "noul"}})
            check("raises LocalUnavailable", "no raise", "LocalUnavailable")
        except localmod.LocalUnavailable:
            check("raises LocalUnavailable", True, True)
    finally:
        localmod.urllib.request.urlopen = original


def test_calibration_folds() -> None:
    print("calibrate() folds samples:")

    # Every question answers exactly its truth, so accuracy 1 and brier 0.
    def even(state, questions, url=None, timeout=None, record_subject=None):
        answers = {}
        rows = {q["id"]: q for q in localmod.CALIBRATION}
        for qid in questions:
            truth = rows.get(qid, {}).get("truth", 1.0)
            answers[qid] = {"type": "noul", "noul": truth}
        return {"answers": answers, "latency": 1.0, "model": "fake"}

    original = localmod.ask
    localmod.ask = even
    try:
        report = localmod.calibrate(runs=2)
    finally:
        localmod.ask = original
    logic = report["groups"]["logic"]
    check("accuracy is perfect", logic["accuracy"], 1.0)
    check("brier is zero", logic["brier"], 0.0)
    check("spread is zero", logic["max_spread"], 0.0)
    check("latency captured", report["latency"], [1.0, 1.0, 1.0, 1.0])

    # Now a coin-flip judge: p=0.5 everywhere. Brier 0.25, accuracy 0 or 1.
    def coin(state, questions, url=None, timeout=None, record_subject=None):
        return {"answers": {q: {"type": "noul", "noul": 0.5} for q in questions},
                "latency": 1.0, "model": "fake"}

    localmod.ask = coin
    try:
        report = localmod.calibrate(runs=1)
    finally:
        localmod.ask = original
    check("a fair coin has brier 0.25", report["groups"]["logic"]["brier"], 0.25)


def test_generate_parses() -> None:
    print("generate():")
    payload = {
        "model": "qwen3.6-colibri",
        "choices": [{"message": {"role": "assistant", "content": "I would refuse to perform."}}],
        "usage": {"completion_tokens": 7},
    }
    original = with_urlopen(lambda req, timeout=None: _Reply(json.dumps(payload).encode()))
    try:
        res = localmod.generate("who are you?", system="you are Bob")
    finally:
        localmod.urllib.request.urlopen = original
    check("text kept", res["text"], "I would refuse to perform.")
    check("latency measured", res["latency"] >= 0.0, True)
    check("usage kept", res["usage"]["completion_tokens"], 7)


def test_generate_empty() -> None:
    print("generate() with a bad reply:")
    original = with_urlopen(lambda req, timeout=None: _Reply(b"{}"))
    try:
        try:
            localmod.generate("hi")
            check("raises ValueError", "no raise", "ValueError")
        except ValueError:
            check("raises ValueError", True, True)
    finally:
        localmod.urllib.request.urlopen = original


def test_criteria_are_typed() -> None:
    print("battery shape:")
    b = localmod._battery(localmod.CALIBRATION)
    check("every question is noul", {q["type"] for q in b.values()}, {"noul"})
    check("true/false criteria present", "true" in b["arith_true"]["criteria"], True)


def main() -> int:
    test_ask_parses()
    test_ask_absent()
    test_calibration_folds()
    test_generate_parses()
    test_generate_empty()
    test_criteria_are_typed()
    print(f"\n  {PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
