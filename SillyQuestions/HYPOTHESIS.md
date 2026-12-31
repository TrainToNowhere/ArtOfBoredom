# Working Hypothesis

Status: **untested** (stage 1 builds the measurement). Last updated: 2026-12-29.

## Underlying insight

The whole system is based on one insight: **loose knowledge without a concrete link to its application and benefit
is nothing but empty ballast, and does not help in a solution-oriented process.**
The hypothesis below follows from it: knowledge is stored under the question it answers and retrieved when a task raises
that question. The insight itself is a premise and is not tested separately.

## Main hypothesis

Claude Code solves similar tasks more reliably, at an acceptable cost, when it stores the knowledge it generates while
solving a task, indexed by the questions that knowledge answers, and retrieves it on purpose through the same or
similar questions when a similar task comes up — instead of starting from scratch every time.

## Sub-hypotheses and how each is tested

| # | Sub-hypothesis | Test | Threshold / signal |
|---|---|---|---|
| H1 | **Repetition:** in real use, subtasks recur often enough for a memory to pay off. | `make stats` after 40 real cases with a new entry: share of subtasks whose entry helped again later (see "How H1 is counted"). | ≥ 20 %; below → stop and rethink. |
| H2 | **Questions as the index:** similar tasks produce similar questions; canonical questions plus aliases are a more stable key than the task text, also across German and English. | Evaluation funnel step "retrieved"; duplicate question rate; hit quality per prompt language. | Reported; failures show up as low "retrieved" rates. |
| H3 | **Generating and storing:** while solving, the reasoner notices new knowledge and reports it with a justification; the memory stores it with its verification level (logic > human > self > none). | Evaluation funnel step "stored" (a write in the original's session that states the pair's fact). | Reported per arm. |
| H4 | **Targeted recall without flooding:** a short hint (≤ 5 items, ids/titles only) plus targeted questions to the `memory` subagent suffice; reranking, verification and proven usefulness pick the right entries. | Funnel step "retrieved"; hint follow-up rate. | Reported. |
| H5 | **Applying without harm:** retrieved knowledge improves the result and rarely misleads. | Evaluation, arm B (memory) vs arm A (no memory), on the 8 variant tasks. | Go needs B − A ≥ 20 pp; harm rate ≤ 5 %. |
| H6 | **Acceptable cost:** subagent, hooks and hints cost at most 1.5× the tokens per success. | Tokens per success B ÷ A (logic class). | ≤ 1.5. |
| H7 | **The LLM judgement step pays off:** stage-3 judgement by the `memory` subagent beats plain ranking. | Arm B vs arm C (`memory-nojudge`). | Reported only; not part of the go decision. |
| H8 | **The complexity pays off:** arm B beats arm D (same reasoner, one notes file as memory) on the variants. | Evaluation, arm B vs arm D, on the 8 variant tasks. | Go needs B − D ≥ 10 pp; B − D ≤ 0 → no-go; D inactive → grey. |

## How H1 is counted

A **subtask** is a step of a case: a question whose answer the memory did not have, so that a new entry was created. The
same question for another ticket is another step. Looking up an entry or updating it is no subtask. A subtask was
**needed again** if a later report says that its entry, or a later version of it, helped. `MEMORY-GUIDE.md` describes
the calculation in detail.

**This rule was changed on 2026-12-29, after looking at the data.** Before, a case with all its follow-ups was one task,
and it recurred if another task had a very similar text. That measured the wrong thing: a ticket consists of many
subtasks that recur within it and in other tickets, and text similarity found only continuations of the same work. The
20 % stayed.

The 44 cases recorded until then shaped the new rule and do not count for it: 122 subtasks, 27 needed again (0.22), 18
of them from another session (0.15). The count starts anew on 2026-12-30. These cases have no steps yet, so there each
question of a case counts once.

**Extended on 2026-12-31:** a new lesson (a rule that later cases test) counts as a new entry like a new answer. No
lesson existed then, so no number counted so far changed. `make stats CATEGORY=<name>` also shows one area separately,
because many similar cases of one area could lift the rate alone.

**Limited on 2026-12-31:** cases with the category `gambler` do not count for H1, and neither does their use of other
entries; `make stats` shows them separately. The sibling project Gambler runs by itself every 30 minutes and shares this
memory. It could deliver the 40 cases within a
few days, and H1 would then be decided by one kind of task that nobody gave. This was fixed before its first run: no
case had this category, so no number counted so far changed. Cases in which a user researched trading count as before.

## Decision rule

- **Go** (continue with stage 2: curator, lessons found across cases, ranking calibration from statistics): B − A ≥ 20
  pp on the variants **and** B − D ≥ 10 pp on the variants **and** the 95 % lower bounds of both > 0 **and** cost ratio
  ≤ 1.5 **and** harm rate ≤ 5 % **and** D active.
- **No-go** (hypothesis refuted or not worth it): B − A ≤ 0 on the variants, or D active and B − D ≤ 0 on the variants,
  or H1 fails in real use.
- **Grey:** anything else → double the evaluation runs.
- **Lower bound:** one-sided 95 % bound of a paired bootstrap over the variant tasks. With 8 tasks it is above zero only
  if at least 3 tasks benefit. If only a bound fails because too few tasks benefit, more runs do not help; more variant
  pairs do.
- **D active:** in every run of arm D the notes file changed after at least one logic original and its notes file never
  grew too large. An inactive D is no fair comparison, so B − D then gives neither go nor no-go; fix arm D and run the
  evaluation again.

## How the evaluation makes the test meaningful

The memory can only be tested seriously if solving a task generates knowledge that a later task needs. Each of the
8 original/variant pairs therefore follows four rules:

1. **Arbitrary:** the needed fact is project-specific (a local convention or tool behaviour); general knowledge cannot
   infer or guess it.
2. **Written nowhere:** the fact appears in no prompt, documentation or visible test of either task.
3. **Generated by work in the original:** a visible signal (failing test, error, mismatching number) shows that the
   naive result is wrong, not why; the reason must be found by investigating.
4. **Needed in the variant without warning:** the naive solution passes all visible tests of the variant and fails its
   hidden checker. In 4 pairs an experiment in the variant could rediscover the fact; in 4 nothing reveals it.

Within one evaluation run, originals run before variants, arms B and C start each run with an empty copy of the
memory and arm D with an empty notes file, so any gain on a variant must come from knowledge generated in that run.

A **calibration run** checks the task set before the evaluation: on each variant, Claude Code without memory must fail
without the fact (at most 1 of 3 runs solved) and succeed when the fact is given as one sentence in the prompt (at least
2 of 3). Pairs that fail are replaced.

## Evidence so far

- Model benchmark (`benchmarks/models/RESULTS.md`): German→English retrieval recall@5 = 1.0 with `bge-m3` +
  `bge-reranker-v2-m3`. Weak evidence for H2: the synthetic dataset is saturated.
- Nothing else is measured yet.

## Known limits of the test

- With rules 2 and 4, arm A fails most variants by design. B − A then mainly shows whether the chain generate → store →
  retrieve → apply works; it does not show how often such experience-based knowledge matters in daily work. H1 covers
  that part.
- The funnel detects "stored" by marker words in memory entries; this is an approximation and needs manual spot checks.
- The evaluation uses 24 variant trials per arm (standard error of B − A about 14 pp); a false go is possible (roughly
  8 % for the 20 pp threshold alone if the memory had no effect, ignoring the correlation between repeated runs of the
  same task). The lower bound over tasks takes that correlation into account and makes a false go less likely
  (simulated without any effect, B − A conditions only: about 8 to 10 % without the bound, 5 to 6 % with it). Its 95 %
  are nominal: with only 8 tasks it is above zero in about 7 % of such cases, not 5 %.
- H1 is cautious and self-reported: entries of the latest cases had no time to be used, and the reasoner itself says
  which entries helped. An existing entry that is not found, or a new entry instead of an update, counts as a new
  subtask. Before H1 is decided, the uses that make the difference are checked by hand against the transcripts. A rate
  just below 20 % is no clear result.
- `human` and `none` tasks are only spot-checked by hand; they inform cost and harm, not learning.
- The 4 rediscoverable variants are all tool/config tasks and the 4 others all data/calculation tasks. Results per
  class therefore cannot separate "rediscoverable" from "task type"; they are reported descriptively only.
- Some originals let the agent infer only the rule, not its reason (e.g. "ids from C-9000 are excluded", not "these are
  QA accounts"). Marker matching then undercounts `stored`; the funnel therefore also reports `wrote` (anything written
  in the original's session).

## Out of scope for stage 1

Curator and memory maintenance, lessons, calibrated ranking weights (stage 2/3 of the design). Lessons written with a
report were added on 2026-12-31, ahead of the curator.
