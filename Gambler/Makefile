.DEFAULT_GOAL := help
.PHONY: help setup lint beautify typecheck test test-live coverage all trade-start trade-stop trade-status trade-run trade-result trade-ideas

MODEL ?=
MODE ?=
COUNT ?=
CLI = uv run python -m gambler.cli
RUN_ARGS = $(if $(MODEL),--model $(MODEL)) $(if $(MODE),--mode $(MODE))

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

test-live: ## Tests against the real Kraken: public prices only
	uv run pytest -m live -v

coverage: ## Unit tests with 100 % branch coverage
	uv run pytest -m "not live" --cov=gambler --cov-branch --cov-fail-under=100

all: lint typecheck coverage ## lint + typecheck + coverage

trade-start: ## Start the system: a run every 30 minutes (spends quota; MODE=<name>[,<name>…], MODEL=<name>)
	@$(CLI) start $(RUN_ARGS)

trade-stop: ## Stop the system; an active run finishes
	@$(CLI) stop

trade-status: ## Is it running, what did the last runs do, which evidence is missing in the memory
	@$(CLI) status

trade-run: ## One run now (spends quota; MODE=<name>, default explorative; MODEL=<name>, default opus)
	@$(CLI) run $(RUN_ARGS)

trade-result: ## Every mode against buy and hold and chance, and what was learned
	@$(CLI) result

trade-ideas: ## The newest experiments: question, reasons, forecasts, trades, result (COUNT=<n>, default 10)
	@$(CLI) ideas $(if $(COUNT),--count $(COUNT))
