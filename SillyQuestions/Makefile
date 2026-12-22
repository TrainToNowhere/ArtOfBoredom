.DEFAULT_GOAL := help
.PHONY: help setup lint beautify typecheck test coverage all benchmark daemon-start daemon-stop daemon-status

SQ_DATA_DIR ?= $(HOME)/.local/share/silly-questions
export SQ_DATA_DIR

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
