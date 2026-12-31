.DEFAULT_GOAL := help
.PHONY: help setup lint beautify typecheck test test-live coverage all trade-start trade-stop trade-status trade-run trade-result

MODEL ?=
CLI = uv run python -m gambler.cli
MODEL_ARG = $(if $(MODEL),--model $(MODEL))

KRAKEN_VERSION := 0.6.0
KRAKEN_ARCHIVE := kraken-cli-x86_64-unknown-linux-gnu
# The minisign signature of this archive was checked against the published key of kraken-cli on 2026-12-31.
KRAKEN_SHA256 := c1a15f912e92f0a3cbe43684547a6db8fb64e0be8fa26178ce49746a1d64aafb
KRAKEN_URL := https://github.com/krakenfx/kraken-cli/releases/download/v$(KRAKEN_VERSION)/$(KRAKEN_ARCHIVE).tar.gz

help: ## List available targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

setup: .tools/kraken ## Install dependencies and the pinned kraken binary (into .tools/, no installer)
	uv sync

.tools/kraken:
	mkdir -p .tools/download
	curl --proto '=https' -sfL -o .tools/download/kraken.tar.gz $(KRAKEN_URL)
	echo "$(KRAKEN_SHA256)  .tools/download/kraken.tar.gz" | sha256sum --check --quiet
	tar -xzf .tools/download/kraken.tar.gz -C .tools --strip-components=1 $(KRAKEN_ARCHIVE)/kraken $(KRAKEN_ARCHIVE)/LICENSE
	touch $@

lint: ## ruff check + format check
	uv run ruff check
	uv run ruff format --check

beautify: ## Auto-fix style (ruff format + check --fix)
	uv run ruff format
	uv run ruff check --fix

typecheck: ## mypy --strict on src
	uv run mypy --strict src

test: ## Unit tests (no network)
	uv run pytest -m "not live"

test-live: ## Tests against the real Kraken: prices and a paper workspace of their own
	uv run pytest -m live -v

coverage: ## Unit tests with 100 % branch coverage
	uv run pytest -m "not live" --cov=gambler --cov-branch --cov-fail-under=100

all: lint typecheck coverage ## lint + typecheck + coverage

trade-start: ## Start the system: the agent runs every 30 minutes (spends quota; MODEL=<name>, default opus)
	@$(CLI) start $(MODEL_ARG)

trade-stop: ## Stop the system; an active run finishes
	@$(CLI) stop

trade-status: ## Is it running, what did the last runs do, which evidence is missing in the memory
	@$(CLI) status

trade-run: ## One run now (spends quota; MODEL=<name>, default opus)
	@$(CLI) run $(MODEL_ARG)

trade-result: ## Portfolio and forecasts against buy and hold, chance and the base rate
	@$(CLI) result
