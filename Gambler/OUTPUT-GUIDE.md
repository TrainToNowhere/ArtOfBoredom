# Output guide

How to read what the `make trade-*` commands print. All money is simulated, in USD; every mode starts with 10,000.
Times marked `UTC` or ending in `Z` are UTC; `next run` is local time.

| Command | Answers |
|---|---|
| `make trade-result` | Is the agent any good? |
| `make trade-ideas` | What did it try, why, and what came of it? |
| `make trade-status` | Is the system running, and did the last runs work? |
| `make trade-start`, `trade-stop`, `trade-run` | Did the command work? |

## `make trade-result`

`This proves nothing yet` stands at the top until there are 20 settled forecasts and 14 days. Until then, every number
below it can be luck.

### Result

| Column or line | Meaning |
|---|---|
| `value USD` | the account at the start of the last run: cash and open positions |
| `change` | `value USD` compared with the start |
| `buy+hold` | the change if the money had been in half BTC, half ETH; the agent should beat it |
| `closed` | number of ended positions |
| `won` | share of the ended positions with a profit after costs |
| `beats chance` | share of 1,000 random traders that did worse; without skill 50 % on average, but a single value can be anything by luck |
| `… after the last run` | where the money comes from: start, ended positions, open positions |

Example: `10,000.00 -145.63 closed +147.12 open = 10,001.49`. Ended positions lost 145.63. The open ones were worth 147.12
more than was put in, at the prices at the start of the last run. That gain is not safe: prices change, and closing still
costs a fee. The sum can differ from `value USD`, because it includes what the agent traded in the last run.
`beats chance` uses the same sum.

### Risk

| Column | Meaning |
|---|---|
| `max loss` | the largest fall from an earlier peak |
| `per day` | how much the value fluctuates from day to day; 0 with fewer than three days |
| `exposure` | size of all positions with leverage, as a share of the account |
| `largest coin` | money in the coin with the most money in it, as a share of the account |
| `not BTC/ETH` | money in other coins, as a share of the account |

`buy+hold` is the same number for half BTC, half ETH. The last three columns are means over all runs.

### Forecasts of the agent

| Column or line | Meaning |
|---|---|
| `settled`, `void` | the outcome is known; no price was known, so it does not count |
| `agent`, `base rate` | Brier score: the mean squared error of the probabilities. 0 is perfect, lower is better |
| `agent better by` | the advantage over the base rate (how often such a move happened before); negative is worse |
| `said 29%, came true 23%` | of forecasts with a similar probability; the closer both numbers, the better |

### Experiments

`hold` and `failed` count the conclusions of the agent. Experiments that are running or unclear are in neither.

| Column | Meaning |
|---|---|
| `forecasts` | settled ones, also those that the script made to test rules |
| `came true`, `base rate` | the share that came true, and the share that was usual before |
| `closed USD` | profit of the **ended** positions of all modes; 0.00 often means that none has ended yet |

### Patterns and rules

| Line | Meaning |
|---|---|
| `Patterns checked against the past` | `promising` only counts if it is clearly more than `chance alone` |
| `Rules tested with new forecasts` | rules with own cases; compare `confirmed` with what chance would confirm |
| `Rules watched now` | the script makes a forecast whenever the condition of such a rule is met; the forecasts are those of all rules so far, also ended ones |

## `make trade-ideas`

The newest experiments first, 10 without `COUNT=<n>`. The head of each shows its id, the kind of idea, the time and
the state.

| Label | Meaning |
|---|---|
| `question`, `expects` | what the agent wanted to know, and its hypothesis |
| `forecast` | coin, move and time; `calm`, `medium` or `wild` is how much the coin moves compared with the others, `hardly traded` has too little volume to compare |
| `chance` | the probability (of a watched rule: from past prices), the usual share, and the outcome |
| `trade`: `open, now …` | profit at the prices of the last run, before the fee of closing |
| `trade`: `ended (…) with …` | why it ended, and the final profit |
| `trade`: `… order waits for …` | not bought or sold yet; the price that it waits for |
| `trade`: `cancelled (…)` | it never opened, and why |
| `because` | the reason that the agent wrote down; for a watched rule, the script |
| `result` | forecasts that came true, and the profit of the ended positions |
| `learned` | the conclusion of the agent |

`COVERED SO FAR` counts all forecasts of the agent and all its positions, not only those shown; cancelled orders
only count under `entry`. `never` marks what it has not tried.

## `make trade-status`

| Line | Meaning |
|---|---|
| `running; next run` / `not running` | whether the timer is active |
| `the last … runs failed` | only from 5 failed runs in a row on |
| `last runs` | number, start, mode, status, duration, tokens, and the beginning of the report of the agent or why the run did not work |
| `experiments; forecasts; positions and orders` | everything so far, forecasts of the script included |
| `evidence … not in the memory yet` | results for rules that the memory lacks, each listed below: rule, time, supports or contradicts, forecast. 0 is good; what was offered to the agent several times in vain stays listed |
| `cases without the category 'gambler'` | only if there are any: the memory filed them wrongly |

| Status of a run | Meaning |
|---|---|
| `running` | not finished |
| `done` | worked |
| `limit` | the usage limit of Claude was reached; does not count as a failure |
| `skipped` | the memory daemon did not answer; does not count as a failure |
| `failed` | an error or too slow; after 5 in a row the system stops itself |

## `make trade-start`, `make trade-stop`, `make trade-run`

| Output | Meaning |
|---|---|
| `started with mode …; next run: …` | the timer is active |
| `already running; …` | nothing was changed; run `make trade-stop` first to change the mode or the model |
| `stopped; an active run finishes` | no new runs |
| `not running` | there was nothing to stop |
| `done (… tokens): …` | result of `make trade-run`: status, tokens and the report of the agent |
| `stopped the system: … runs failed in a row` | the timer is off; `make trade-start` continues |
| `skipped: another run is active` | `make trade-run` did nothing |
| `error: …` | the command did not work; the text says why |
