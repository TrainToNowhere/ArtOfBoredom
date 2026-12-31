# Gambler

**Question:** Can an AI teach itself to trade, just by observing, trying and researching?

An agent runs every 30 minutes. It looks at live prices of crypto coins, makes forecasts that can turn out wrong, trades
with **simulated** money (10,000 USD at the start) and learns from what became of its forecasts. What it learns is kept
in the memory of the sibling project [SillyQuestions](../SillyQuestions/README.md). No real money, no account, no keys.

Whether it learns anything is measured, not assumed: against buy and hold, against chance, and against the base rate.

## Start

Needs Linux with systemd, `uv`, a logged-in `claude`, and `../SillyQuestions` set up (`make setup` there).

```bash
make setup                              # dependencies and the pinned kraken binary (in .tools/, no installer)
make daemon-start                       # in ../SillyQuestions: the memory
make trade-start                        # the agent runs at minute 0 and 30 (spends quota)
```

| Command | Meaning |
|---|---|
| `make trade-start` | Start the system. `MODEL=sonnet` chooses another model than Opus. Continues with the same portfolio. |
| `make trade-stop` | Stop it. A run that is active finishes. |
| `make trade-status` | Is it running, what did the last runs do, which evidence is missing in the memory |
| `make trade-run` | One run now |
| `make trade-result` | The comparison, see below |

The system ends when you log out or switch the computer off; `make trade-start` continues. Missed runs are not made up
for. Forecasts that became due meanwhile are settled later with the price of their due time: to the minute within 12
hours, to 15 minutes within 7 days, to the hour within 30 days. Without a price that is close enough for the horizon a
forecast is void. After 5 failed runs in a row the system stops itself; a usage limit is no failure.

## How it learns

1. **Forecast.** "In 6 hours SOL is at least 1 % above now, probability 40 %." The horizon is free, from 1 hour to 30
   days. A script stores price, time and base rate (how often that happened in the past). Nothing of it can be changed.
   At most five in one run, and none that says nearly the same as an open one.
2. **Order.** Only with an open forecast for the same coin. The position stays until the agent sells it.
3. **Settlement.** A script compares the forecast with the price at the due time. The agent has no say in it.
4. **Lesson.** A rule "when X, then Y" goes into the memory. Later forecasts that name the lesson beforehand test it.
   The memory calculates its standing, from 20 independent cases on.

Forecasts that overlap count once for a lesson, in all coins together: coins mostly move together, so they show the same
event. A lesson with a horizon of 7 days therefore needs at least 20 weeks, one with 4 hours at least 3 days.

## Reading `make trade-result`

- **Portfolio:** the agent next to buy and hold (half BTC, half ETH, bought at the start), both after costs.
- **Risk:** largest loss from a peak, fluctuation per day, mean share of the largest position and of the coins besides
  BTC and ETH.
- **Chance:** the share of 1,000 random traders that the agent beats. They order at the same times for the same amounts,
  but any coin and any side.
- **Forecasts:** Brier scores per week. "Agent better by" above 0 means that the agent knows more than the base rate.
  This shows learning earlier than the portfolio does.

Profit over a few weeks is mostly luck. The output says so until there are 20 settled forecasts and 14 days.

## Rules of the simulation

- All coins that Kraken trades against USD (more than 500). Currencies and stablecoins are left out by
  `config/markets.json`.
- 0.4 % fee and 0.05 % slippage per order: buying and selling again costs about 0.9 %.
- Market orders only. The smallest order is 10 USD or the minimum of the market. All orders of 24 hours in one coin
  together may reach 1 % of its volume of 24 hours: the simulation fills any amount at the best price, which would make
  thin coins look too good.
- No forecast where hardly anybody trades: ask and bid more than 1 % apart, or a last price outside of them. There the
  next trade would move the price, and predicting that is no achievement.

## Security

- `kraken` is started in one place only (`src/gambler/kraken.py`). It builds prices and paper orders, never a real
  order. The process gets a fixed, minimal environment and its own home folder. The binary is pinned by its SHA-256.
- The agent has no shell and no files. It has the tools of `src/gambler/server.py`, the memory subagent, web search, and
  web pages of the domains in `config/trader-settings.json`. Everything else is refused.
- **Remaining risk:** the memory is shared and also holds knowledge of other projects. A prepared web page could try to
  make the agent put some of it into a web search. The prompt forbids it; that is an instruction, not a barrier.
  Claude Code also tells the agent the e-mail address of the account, and has no documented setting against it.

## Structure

| Path | Content |
|---|---|
| `agents/trader.md` | profile of the agent |
| `src/gambler/run.py` | one run: prices, settlement, agent |
| `src/gambler/forecasts.py`, `trading.py` | forecasts and evidence, orders and portfolios |
| `src/gambler/server.py`, `briefing.py` | what the agent can do and see |
| `src/gambler/result.py` | the comparison |
| `data/` (not in git) | `gambler.db` with runs, prices, forecasts and trades; `kraken/` with the paper accounts |

What a run taught is visible in `../SillyQuestions`: `make path` shows the latest case, `make stats CATEGORY=gambler`
the numbers. These cases do not count for the hypothesis of SillyQuestions.

## Development

`make all` runs lint, type check and the unit tests with 100 % branch coverage, without network. `make test-live` asks
the real Kraken for prices and trades in a paper account of its own. A new `kraken` version needs new checksums
(`Makefile`, `kraken.py`) and newly recorded answers in `tests/fixtures/kraken`.
