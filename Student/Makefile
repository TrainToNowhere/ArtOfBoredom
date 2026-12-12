# Fragments — question-based persistent learning machine.
# Common entry points (all English artifacts; run from this directory).

MODEL ?= qwen2.5-coder-local:latest
TEACHER ?= qwen3-coder-30b-a3b:latest
BASE ?= http://127.0.0.1:11434/v1
ENV = TURNS_PROVIDER=custom TURNS_BASE_URL=$(BASE) TURNS_MODEL=$(MODEL)

.PHONY: test cold warm transfer metrics ablations eval summary canon-probe heldout heldout-check stream help

test:            ## run the unit test suite (no server needed)
	python3 -m unittest discover -s tests -v

cold:            ## base corpus, cold (empty memory), with teacher escalation
	$(ENV) python3 eval_corpus.py $(RUN) --reset --escalate $(TEACHER)

warm:            ## base corpus, warm (reuse data/qmem.jsonl)
	$(ENV) python3 eval_corpus.py $(RUN)

transfer:        ## transfer corpus (disguised building blocks), warm
	$(ENV) python3 eval_transfer.py $(RUN)

metrics:         ## regenerate data/eval/METRICS.json + .md (needs local embedder)
	python3 eval_metrics.py

ablations:       ## mandatory ablations; e.g. make ablations SEEDS=3
	$(ENV) python3 eval_ablations.py $(RUN) '' $(SEEDS)

scale:           ## memory-growth corpus; e.g. make scale MODE=warm
	$(ENV) python3 eval_scale.py $(MODE)

heldout-check:   ## validate the held-out tasks (reference green, stub red; no LLM)
	python3 tools/check_heldout.py

heldout:         ## held-out eval; e.g. make heldout RUN=x MEMORY=warm REPEATS=3
	$(ENV) python3 eval_heldout.py $(RUN) --memory $(or $(MEMORY),cold) --repeats $(or $(REPEATS),3) $(if $(TEACHER_ON),--escalate $(TEACHER),)

stream:          ## stream eval live vs empty memory; e.g. make stream RUN=s1 ORDERS=5 FAMILIES="versions caches"
	$(ENV) python3 eval_stream.py $(RUN) --orders $(or $(ORDERS),5) $(if $(FAMILIES),--families $(FAMILIES),) $(if $(TEACHER_ON),--escalate $(TEACHER),)

eval: test heldout-check metrics ## run everything verifiable locally

summary:         ## one-screen summary of every data/eval/*.json
	python3 tools/summarize_results.py

canon-probe:     ## colibri deterministic canonicalizer probe (needs colibri :8000)
	python3 experiments/canonicalizer/colibri_probe.py

help:            ## show this help
	@grep -E '^[a-zA-Z_-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*##' '{printf "  %-12s %s\n", $$1, $$2}'
