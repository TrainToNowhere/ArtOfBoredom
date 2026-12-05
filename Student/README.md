# @Student — Persistent Learning Machine

This directory contains the seed implementation of a local, question-based learning system for programming tasks.

## Structure

- `SYSTEM_PROMPT.md` — Instructions for an AI developer working on this project. Maximum freedom after one successful build-and-test.
- `CONCEPT.md` — The concept: store knowledge as questions, verify with tests, learn like a human.
- `data/` — Runtime data (question memory, negative archive, clusters).
- `src/` — Source code (orchestrator, retrieval, generator, verifier, consolidation).

## Constraint

Build and run the system once end-to-end. After that, the developer (human or AI) has total freedom to change anything.

## Goal

A machine that learns persistently and durably, like a human, while solving programming tasks.