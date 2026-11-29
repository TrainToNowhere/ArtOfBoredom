# turns — drive AI request turns with a measured context window.
#
#   make run                 start the interactive app against the local model
#   make once MSG='...'      one prompt, one answer
#   make doctor              is the endpoint there? which model? which key?
#
# Everything is passed as TURNS_* environment variables, so values may contain
# spaces. For multi-line system prompts, prefer SYSTEM_FILE over SYSTEM.
# Full reference: MAKEFILE.md

PYTHON ?= python3
TURNS  := $(PYTHON) -m turns

# --- endpoint ---------------------------------------------------------------
PROVIDER       ?= local
BASE_URL       ?=
API_KEY        ?=
MODEL          ?=

# --- context window ---------------------------------------------------------
CONTEXT_WINDOW ?= 32768
RESERVE_OUTPUT ?=
NOTIFY_AT      ?=
WARN_AT        ?=
COMPACT_AT     ?=
KEEP_RECENT    ?= 8
SUMMARY_TOKENS ?=

# --- generation -------------------------------------------------------------
TEMPERATURE ?= 0.7
MAX_TOKENS  ?=
TIMEOUT     ?= 300
RETRIES     ?= 3
STREAM      ?= 1

# --- tools ------------------------------------------------------------------
TOOLS       ?= 1
TOOL_ROUNDS ?= 8
TOOLS_FILE  ?=

# --- conversation -----------------------------------------------------------
WORKSPACE   ?= .
SYSTEM      ?=
SYSTEM_FILE ?=
SESSION_DIR ?=

# --- autonomous mode --------------------------------------------------------
AUTO_TURNS ?= 10
DONE       ?= DONE
CONTINUE   ?= Continue. If the task is complete, reply with only $(if $(DONE),$(DONE),your final answer).

# --- one-shot / listing -----------------------------------------------------
MSG  ?=
SESSION ?= latest
LAST    ?= 12
LIMIT   ?= 20

# Recursive (=), so target-specific PROVIDER overrides reach the recipe.
export TURNS_PROVIDER       = $(PROVIDER)
export TURNS_BASE_URL      = $(BASE_URL)
export TURNS_API_KEY       = $(API_KEY)
export TURNS_MODEL         = $(MODEL)
export TURNS_CONTEXT_WINDOW = $(CONTEXT_WINDOW)
export TURNS_RESERVE_OUTPUT = $(RESERVE_OUTPUT)
export TURNS_NOTIFY_AT     = $(NOTIFY_AT)
export TURNS_WARN_AT       = $(WARN_AT)
export TURNS_COMPACT_AT    = $(COMPACT_AT)
export TURNS_KEEP_RECENT   = $(KEEP_RECENT)
export TURNS_SUMMARY_TOKENS = $(SUMMARY_TOKENS)
export TURNS_TEMPERATURE   = $(TEMPERATURE)
export TURNS_MAX_TOKENS    = $(MAX_TOKENS)
export TURNS_TIMEOUT       = $(TIMEOUT)
export TURNS_RETRIES       = $(RETRIES)
export TURNS_STREAM        = $(STREAM)
export TURNS_TOOLS         = $(TOOLS)
export TURNS_TOOL_ROUNDS   = $(TOOL_ROUNDS)
export TURNS_TOOLS_FILE    = $(TOOLS_FILE)
export TURNS_WORKSPACE     = $(WORKSPACE)
export TURNS_SYSTEM        = $(SYSTEM)
export TURNS_SYSTEM_FILE   = $(SYSTEM_FILE)
export TURNS_SESSION_DIR   = $(SESSION_DIR)
export TURNS_PROMPT        = $(MSG)
export TURNS_AUTO_TURNS    = $(AUTO_TURNS)
export TURNS_DONE          = $(DONE)
export TURNS_CONTINUE      = $(CONTINUE)

.DEFAULT_GOAL := help
.PHONY: help run chat local openrouter once auto tools context doctor sessions show test check clean

help:
	@echo "turns — AI request turns with a measured, managed context window"
	@echo ""
	@echo "  make run              start chatting (alias: make chat)"
	@echo "  make local            same, forced to the local provider"
	@echo "  make openrouter       same, forced to OpenRouter (needs OPENROUTER_API_KEY)"
	@echo "  make once MSG='...'   one prompt, one answer, then exit"
	@echo "  make auto MSG='...'   autonomous until AUTO_TURNS or the stop line"
	@echo "  make doctor           check endpoint, model, key, and budget"
	@echo "  make context          show the window budget and its watermarks"
	@echo "  make tools            list the tools the model may call"
	@echo "  make sessions         list recorded sessions"
	@echo "  make show [SESSION=ID]  print a recorded session"
	@echo "  make test             run the unit tests"
	@echo "  make check            compile everything, then test"
	@echo "  make clean            remove __pycache__ and test caches"
	@echo ""
	@echo "Common variables (current values):"
	@echo "  PROVIDER=$(PROVIDER)  MODEL=$(MODEL)  CONTEXT_WINDOW=$(CONTEXT_WINDOW)"
	@echo "  RESERVE_OUTPUT=$(RESERVE_OUTPUT)  TEMPERATURE=$(TEMPERATURE)  TOOLS=$(TOOLS)"
	@echo "  WORKSPACE=$(WORKSPACE)  SESSION_DIR=$(SESSION_DIR)"
	@echo ""
	@echo "Example: make run MODEL=qwen3.6-colibri CONTEXT_WINDOW=65536 WARN_AT=0.75"

run: chat

chat:
	@$(TURNS) chat $(if $(RESUME),--resume "$(RESUME)")

local: PROVIDER = local
local: chat

openrouter: PROVIDER = openrouter
openrouter: chat

once:
	@$(TURNS) once $(if $(RESUME),--resume "$(RESUME)")

auto:
	@$(TURNS) auto $(if $(RESUME),--resume "$(RESUME)")

tools:
	@$(TURNS) tools

context:
	@$(TURNS) context

doctor:
	@$(TURNS) doctor

sessions:
	@$(TURNS) sessions --limit "$(LIMIT)"

show:
	@$(TURNS) show "$(SESSION)" --last "$(LAST)"

test:
	@$(PYTHON) -m unittest discover -s turns -t . -v

check:
	@$(PYTHON) -m compileall -q turns
	@$(MAKE) --no-print-directory test

clean:
	@find turns -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
	@rm -rf .pytest_cache
	@echo "cleaned"
