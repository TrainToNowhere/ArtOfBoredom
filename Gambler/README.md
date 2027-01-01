# Gambler

**Question:** Can an AI teach itself to trade, just by observing, trying and researching?

## Concept

An agent runs every 30 minutes and looks at live prices of crypto coins. It asks "what happens if …?", tries it with
**simulated** money (10,000 USD), looks at the result and asks the next question. It may use every technique: long and
short, leverage, limit and stop orders, stop-loss, take-profit, trailing stops, pair trades. Rules that it finds go into
the memory of the sibling project [SillyQuestions](../SillyQuestions/README.md), are tested there by new forecasts, and
are used again. No real money, no account, no keys.

## Hypothesis

> An agent that experiments and remembers finds rules of the market that also hold for new forecasts.

| Expected | Measured by | Speaks against it |
|---|---|---|
| Its forecasts become better than the base rate | Brier score per week | no advantage, or none that grows |
| More rules are confirmed than chance explains | confirmed rules against 3 to 8 % of the tested ones | only as many as chance |
| Confirmed rules earn money after costs | mode `proven` against buy and hold and random traders | it does not beat both |

A "no" is a likely and useful result: many others search the same prices, and in and out costs about 1.7 % at first.
Profit over a few weeks is mostly luck.

## Design

```
every 30 minutes:  prices → settle forecasts, play stops and targets → test watched rules → agent
agent:             market → questions → known → memory and what_if → experiments with forecasts and positions → report
```

1. **Experiment:** a question, a hypothesis, a kind of idea. `what_if` checks an idea against past prices first.
2. **Forecast:** "in 6 hours SOL is at least 1 % above now, probability 40 %." It cannot be changed. A script stores
   price and base rate (how often that happened before) and settles it; the agent has no say in it.
3. **Position:** only with an open forecast. It ends at the latest when that is due.
4. **Rule:** a lesson "when X, then Y" in the memory. The script makes a forecast whenever X is met, and only these
   count for a watched rule, so the agent cannot pick the good moments. From 20 independent cases on, the memory says
   `confirmed`, `refuted` or `open`.

`ARCHITECTURE.md` shows the parts and how a run goes. `MEMORY-GUIDE.md` explains what is remembered, where, and how it
is used again.

**Decisions**

- **Questions come from the market, not from a briefing.** What a briefing shows steers the agent. So it names only what
  needs an action. The agent sees the market, asks about ten questions, and only then looks up with `known` what was
  tried before. The first experiment of a run is refused until it did.
- **Chance keeps the questions different:** the script draws three kinds of ideas and a calm, a medium and a wild coin
  for every run. Otherwise a language model would ask the same obvious questions every time.
- **One call for an idea:** `experiment` takes the forecasts and positions along, because every further call of the model
  reads the whole conversation again. What is refused is named and does not undo the rest.
- **No reminder without news:** the Stop hook of SillyQuestions reminds the agent of its report, unless its last message
  says `Nothing to report to the memory.` (option `--unless-said` in `agents/trader.md`).
- **Exploring is not the same as high risk.** Rules can be anywhere, but the largest moves catch the eye. So one
  of the drawn coins is always a calm one, and `make trade-ideas` shows a table of what was covered: calm, medium and
  wild coins, directions, horizons, sizes, leverage, orders and exits.
- **Past prices never prove anything.** Whoever checks enough patterns finds some that look good by chance: about 2 % of
  those without any effect. So `make trade-result` shows how many hits chance alone would give.
- **A confirmed rule must beat two base rates:** the one it was made with (checked by the memory) and those of the days
  of its tests (checked here). In a livelier market large moves become more frequent, with any rule or none.
- **Random traders pay what the agent paid** and trade when it does, only coin and direction are drawn. An agent without
  skill beats half of them.
- **Overlapping forecasts count once** for a rule, in all coins together, because coins mostly move together.
- **Own simulation** (`positions.py`), because the paper trading of `kraken` has either no short and no stops, or no
  separate accounts. Between two runs it replays the candles, and assumes the worse order whenever they leave it open.
- **Real costs:** the fees of Kraken by volume (from 0.40 % for waiting orders and 0.80 % for others), 0.05 % slippage,
  the spread, and margin fees every 4 hours. With 40 % of its money left, a position with borrowed money is liquidated.
- **No unrealistic fills:** at most 1 % of the daily volume of a coin, and no forecast where hardly anybody trades.

| Mode | Behaviour | Per coin | Leverage |
|---|---|---|---|
| `explorative` (default) | new experiments in every run over the whole range of risk, up to 10 forecasts | no limit | up to the market's limit |
| `balanced` | ideas that worked, small experiments | 25 % | 3 |
| `defensive` | few positions, half stays cash | 10 % | none |
| `proven` | only rules that the memory has confirmed | 25 % | 3 |

Every mode has an account and a buy-and-hold comparison of its own; what is learned is shared. Several modes take turns.

## Start

Needs Linux with systemd, `uv`, a logged-in `claude`, and `../SillyQuestions` set up (`make setup` there).

```bash
make setup                                  # dependencies and the pinned kraken binary (in .tools/, no installer)
make daemon-start                           # in ../SillyQuestions: the memory
make trade-start                            # a run at minute 0 and 30 (spends quota)
make trade-start MODE=explorative,proven    # the modes take turns; MODEL=sonnet chooses another model than Opus
```

`make trade-stop` stops it, `make trade-status` shows the last runs, `make trade-run` makes one run now, and
`make trade-result` compares the modes, forecasts, kinds of ideas and rules. `make trade-ideas` shows the newest
experiments: what the agent asked, what it expected and why, its forecasts and trades, and what came of them
(`COUNT=30` shows more). They are the reasons that the agent wrote down; its thoughts are not recorded.
`OUTPUT-GUIDE.md` explains how to read what these commands print.

The system ends at logout or shutdown; `make trade-start` continues. Whatever became due meanwhile is settled with the
prices of that time, which reach back 30 days. After 5 failed runs in a row it stops itself. If a new
version of the code needs another book, `make trade-start` says so: move `data/gambler.db` away to begin a new one. Then all rules
are tested anew, also those that the memory calls confirmed.

## Security

- `kraken` is only started by `src/gambler/kraken.py`, and only for public prices. The binary is pinned by its SHA-256
  and runs with a minimal environment and a home folder of its own.
- The agent has no shell and no files: only the tools of `src/gambler/server.py`, the memory, web search, and pages of
  the domains in `config/trader-settings.json`.
- **Remaining risk:** the memory also holds knowledge of other projects. A prepared web page could try to make the agent
  put some of it into a web search. The prompt forbids it; that is an instruction, not a barrier. Claude Code also tells
  the agent the e-mail address of the account, and has no documented setting against it.

## Development

| Path | Content |
|---|---|
| `agents/trader.md` | profile of the agent |
| `src/gambler/run.py`, `modes.py` | one run, the modes |
| `src/gambler/experiments.py`, `forecasts.py`, `patterns.py` | experiments, forecasts and evidence, `what_if` and rules |
| `src/gambler/positions.py`, `markets.py`, `history.py` | simulation, costs and limits, past prices |
| `src/gambler/server.py`, `briefing.py` | what the agent can do, and what needs an action |
| `src/gambler/known.py`, `coverage.py` | the closest earlier work for a question, and what was covered |
| `src/gambler/result.py`, `ideas.py` | the comparison, and the experiments for a human |
| `data/` (not in git) | `gambler.db`: everything that happened; `vectors.db`: only a cache for `known` |

`make all` runs lint, type check and the unit tests with 100 % branch coverage, without network. `make test-live` asks
the real Kraken for prices. A new `kraken` version needs new checksums (`Makefile`, `kraken.py`) and newly recorded
answers in `tests/fixtures/kraken`. In `../SillyQuestions`, `make path` shows the latest case and
`make stats CATEGORY=gambler` the numbers; these cases do not count for the hypothesis of that project.
