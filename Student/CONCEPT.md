# Concept: Question-Based Persistent Learning Machine

**Working title:** Fragments (placeholder)  
**Status:** Concept, seed implementation  
**Goal:** Build a machine that learns persistently and durably, like a human, while working on programming tasks.

## Core Idea

Knowledge is not stored as document vectors. It is stored as **questions**. Each question carries a payload: the answer and the approach taken to reach it. Confidence does not come from embedding similarity. It comes from test results — code that compiles, tests that pass, lint that is clean.

The machine works like a human solving a task:

1. It asks a **falsifiable question** about the task.
2. It forms a **hypothesis** (a testable answer).
3. It **retrieves** from memory: has this question been answered before?
4. It **verifies** against reality: run tests, compiler, lint.
5. If red: correct incrementally until green.
6. If totally stuck: **reframe** — change the question, do not just retry.
7. If green: store question + answer + approach as durable memory.

## Memory Schema

One file: `data/qmem.jsonl`. One line per question.

```json
{
  "id": "q_0001",
  "question": "How do I lazy-load an image in Jetpack Compose without flicker?",
  "canonical": "compose lazy image loading",
  "hypothesis": "SubcomposeAsyncImage solves the flicker",
  "answer": "SubcomposeAsyncImage with ...",
  "approach": ["1. Check dependency", "2. Use SubcomposeAsyncImage", "3. Add test"],
  "tests": ["ComposeImageTest.kt"],
  "status": "confirmed",
  "n_confirmed": 3,
  "n_rejected": 0,
  "world_version": "compose-1.7",
  "ts": "2026-12-05T15:00:00Z",
  "source": "manual"
}
```

- `status`: `confirmed` | `rejected` | `untested`
- `n_confirmed` / `n_rejected` are separate counters. An untested entry (0/0) is not the same as a rejected one (0/3).
- `canonical` enables exact hash lookup before any vector search.

## Negative Archive

`data/negativ.jsonl` stores failed hypotheses: question + hypothesis + why the test failed. Prevents repeating the same mistake.

## Retrieval Order

1. Exact match on `canonical` (hash lookup).
2. BM25 over `question` (good for API names, error messages).
3. Embedding similarity (optional, last resort, never a confidence source).

## Verifier

Independent subprocess: `pytest`, `cargo test`, `jest`, `javac`, etc. The verifier must be independent from the code generator to avoid reward hacking (model writes code and test that match each other).

## Reframe Operator

After N failed correction attempts (default 3), the machine changes the question along one axis: different API, different version, different data type, different assumption. The old hypothesis goes to the negative archive. The loop restarts with the new question.

## Consolidation

A background process clusters paraphrased questions, assigns `canonical` keys, archives rejected entries, and keeps untested entries but deprioritizes them. Forgetting is functional, not a defect.

## Constraint

Build and test this concept once end-to-end. After that, everything may be rewritten, extended, or discarded.