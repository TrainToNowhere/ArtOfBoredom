.DEFAULT_GOAL := help
.PHONY: help setup lint beautify typecheck test test-slow coverage all benchmark daemon-start daemon-stop daemon-status eval-calibrate eval-probe eval e2e stats path quarantine-ls

SQ_DATA_DIR ?= $(HOME)/.local/share/silly-questions
export SQ_DATA_DIR

# Evaluation (spends quota): see README "Evaluation harness".
CONFIRM ?= 0
CLAUDE_BIN ?= claude
EVAL_OUT ?= eval-runs/current
EVAL_RUNS ?= 3
EVAL_MODEL ?=
EVAL_SNAPSHOT ?=
E2E_MODEL ?= sonnet
EVAL_ARGS = --out $(EVAL_OUT) --runs $(EVAL_RUNS) --claude-bin $(CLAUDE_BIN) --confirm \
	$(if $(EVAL_MODEL),--model $(EVAL_MODEL)) $(if $(EVAL_SNAPSHOT),--snapshot $(EVAL_SNAPSHOT))

define quota_guard
@echo "WARNING: this runs the real claude headless and spends subscription quota."
@if [ "$(CONFIRM)" != "1" ]; then echo "refusing to run without CONFIRM=1"; exit 1; fi
endef

help: ## List available targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

setup: ## Install dependencies (uv sync)
	uv sync

lint: ## ruff check + format check
	uv run ruff check
	uv run ruff format --check

beautify: ## Auto-fix style (ruff format + check --fix)
	uv run ruff format
	uv run ruff check --fix

typecheck: ## mypy --strict on src
	uv run mypy --strict src

test: ## Fast tests (no slow/e2e)
	uv run pytest -m "not slow and not e2e"

test-slow: ## Slow tests that load the real models (CPU: CUDA_VISIBLE_DEVICES= make test-slow)
	uv run pytest -m "slow and not e2e" -v

coverage: ## Fast tests with 100 % branch coverage
	uv run pytest -m "not slow and not e2e" --cov=silly_questions --cov-branch --cov-fail-under=100

all: lint typecheck coverage ## lint + typecheck + coverage

benchmark: ## Rerun the embedding/reranker benchmark (writes benchmarks/models/*)
	uv run python benchmarks/models/run_benchmark.py

daemon-start: ## Start the memory daemon in the background (loads the real models)
	@if [ -f "$(SQ_DATA_DIR)/daemon.pid" ] && kill -0 "$$(cat $(SQ_DATA_DIR)/daemon.pid)" 2>/dev/null; then \
		echo "daemon already running (pid $$(cat $(SQ_DATA_DIR)/daemon.pid))"; exit 1; fi
	@mkdir -p -m 700 "$(SQ_DATA_DIR)"
	@(umask 077; nohup uv run python -m silly_questions.daemon >> "$(SQ_DATA_DIR)/daemon.out" 2>&1 &)
	@echo "daemon starting; model loading can take a while, check with: make daemon-status"

daemon-stop: ## Stop the memory daemon (SIGTERM: backup, clean shutdown)
	@if [ -f "$(SQ_DATA_DIR)/daemon.pid" ] && kill -0 "$$(cat $(SQ_DATA_DIR)/daemon.pid)" 2>/dev/null; then \
		kill -TERM "$$(cat $(SQ_DATA_DIR)/daemon.pid)"; \
		for i in $$(seq 1 100); do [ -f "$(SQ_DATA_DIR)/daemon.pid" ] || break; sleep 0.2; done; \
		[ ! -f "$(SQ_DATA_DIR)/daemon.pid" ] && echo "daemon stopped" || { echo "daemon did not stop in time"; exit 1; }; \
	else echo "daemon not running"; fi

daemon-status: ## Show whether the memory daemon is running
	@if [ -f "$(SQ_DATA_DIR)/daemon.pid" ] && kill -0 "$$(cat $(SQ_DATA_DIR)/daemon.pid)" 2>/dev/null; then \
		echo "daemon running (pid $$(cat $(SQ_DATA_DIR)/daemon.pid))"; else echo "daemon not running"; fi

eval-calibrate: ## Calibrate the 8 variants with arm A (48 runs; spends quota, needs CONFIRM=1)
	$(call quota_guard)
	uv run python -m silly_questions.eval calibrate $(EVAL_ARGS)

eval-probe: ## 6 probe runs and the extrapolated cost of the full run (spends quota, needs CONFIRM=1)
	$(call quota_guard)
	uv run python -m silly_questions.eval probe $(EVAL_ARGS)

eval: ## Full evaluation, arms A/B/C/D, report and decision (spends quota, needs CONFIRM=1)
	$(call quota_guard)
	uv run python -m silly_questions.eval run $(EVAL_ARGS)

e2e: ## End-to-end tests with the real claude and real models (spends quota)
	@echo "WARNING: this runs the real claude headless (4 tests, several sessions) and spends subscription quota."
	SQ_E2E_MODEL=$(E2E_MODEL) uv run pytest -m e2e -v --tb=short

stats: ## Real-use subtasks and how many were needed again (CATEGORY=<name>: also separately for this category)
	uv run python -m silly_questions.cli stats $(if $(CATEGORY),--category "$(CATEGORY)")

path: ## Show the solution path of a case (CASE=<id>, default: the latest one)
	uv run python -m silly_questions.cli path $(CASE)

quarantine-ls: ## List the answers in quarantine (unconfirmed outside content; read-only)
	uv run python -m silly_questions.cli quarantine ls
