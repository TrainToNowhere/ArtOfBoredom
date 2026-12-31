# Memory Guide

What the memory contains, how each entry comes about, how it is used again, and how the statistics are recorded and
calculated. It describes the code as of 2026-12-31 (store schema version 4).

Related documents: `ARCHITECTURE.md` (parts of the system), `README.md` (operation), `HYPOTHESIS.md` (what is measured
and why), `2026-12-22-silly-questions-memory-design.md` (reasons and decisions).

## In short

1. The `reasoner` solves a task. If it learned something, it sends the `memory` agent one report.
2. The `memory` agent checks the claims against the recorded transcript and stores the knowledge **under the question
   it answers**.
3. In a later task the same or a similar question finds the entry again.
4. Every search, every display and every reported use leaves an event. The statistics per entry are calculated from
   these events; `make stats` also reads the answers, lessons, cases and protocol. No counter is stored.

## 1. What is stored

Everything lies in `~/.local/share/silly-questions` (or `SQ_DATA_DIR`): `memory.db`, and `quarantine.db` for answers
from untrusted sources.

### Knowledge

| Content | Table | Meaning | Example |
|---|---|---|---|
| Question | `question` | The index. A template with parameters, so that one question covers many cases. | "Is Jira ticket {ticket} already implemented in {app}?" |
| Alias | `alias` | Another phrasing of a question, with the confidence of the mapping. | "was ticket X done in app Y" |
| Answer | `answer` | The knowledge itself, with context values, verification, source and validity. This is what "entry" means below. | "As of 2026-12-29: not implemented, composer.json still pins …" |
| Case | `task_case` | One reported piece of work: task, success criterion, outcome, verification, the solution path (section 3), the case it continues (`follows`). | "Check whether ticket X is implemented" |
| Hypothesis | `hypothesis` | What was assumed or tried in a case: `confirmed`, `refuted` (with the suspected cause) or `open`. | "The timeout comes from the proxy" (refuted) |
| Term | `term` | Glossary: which English term stands for a term of the user. Always `proposed` today; nothing sets `accepted` yet. | "Auftrag" -> "order" |
| Lesson | `lesson` | A rule that later cases test: "when `condition`, then `content`", with the base rate (how often that happens without the rule). See "Lessons" below. | "When a test fails only in the full run, then shared state is the cause" |

### Lessons

An answer states what is. A lesson predicts what a **later** case will show, so it can turn out wrong.

- **Origin** (`lesson_origin`): the cases that suggested the rule. They never count as evidence, because a rule always
  fits the cases it was made from.
- **Evidence** (`lesson_evidence`): what a later case showed, `supports` or `contradicts`. The tested situation must
  have begun after the lesson was recorded. One case has one vote, and so has one situation (same `began_at`). A check
  counts only with a transcript stored after the situation began; whether the check itself ran after it, the service
  cannot know. Only `logic` and `human` count; the rest is kept as uncounted.
- **Standing**, calculated on every read, never stored:

| Standing | Condition |
|---|---|
| `untested` | No counted case yet |
| `open` | Fewer than 20 counted cases, or the result can still be chance |
| `confirmed` | From 20 cases on: the lower Wilson bound (z = 2.58) of the share of supporting cases is above the base rate |
| `refuted` | From 20 cases on: the upper Wilson bound is below the base rate |

- **Why so strict:** the standing is looked at after every case, which gives chance many attempts. Calculated for a rule
  without any effect (base rate 0.5): within 100 cases it is confirmed at some point with a probability of 3.1 %, with
  the usual z = 1.96 it would be 12.1 %. The price: a rule that is right in 60 % of the cases is confirmed within 100
  cases only with 43.6 %.
- **Rare expectations:** the bound is less exact there. With a base rate of 0.1 a rule without any effect is confirmed
  within 100 cases with a probability of 5.2 %, with 0.05 with 6.3 % and with 0.01 with 7.9 %; with 0.9 only with 0.5 %.
  With a base rate of 0.01, 2 supporting cases out of 20 are enough. Treat such a confirmation with more care.
- **Repeating a lesson** is refused, also after it was replaced: the copy would forget the evidence. Only a successor
  with another base rate may use the same words, because it shows the history. `get` lists the replaced versions with
  their standing (`previous_versions`), and the search names how many of them were refuted.
- **Untrusted sources:** a lesson has no source and no quarantine. A question that the same report answers from an
  untrusted source takes a lesson only if the user vouches for it. If the report conceals the source, the service
  cannot know.
- **Changing a lesson** needs `supersedes`. The new version starts without evidence, its wording was shaped by the old
  cases.
- **Limits:** cases that depend on each other (the same event reported with two start times) count as independent.
  Whether a reported case really met the condition is the judgement of the agents. A tested case that nobody reports is
  missing.

### Supporting data

| Content | Table | Meaning |
|---|---|---|
| Source | `source` | Where an answer comes from (`own_execution`, `test`, `human`, `web_page`, `file`, `mail`, …) and how far it is trusted. |
| Category | `category` | Free labels on questions and cases; a weak signal in the ranking. |
| Task family | `task_family` | Groups cases whose task texts are very similar (cosine similarity from 0.85). |
| Evidence | `raw_capture` | The redacted transcript of the session. It proves what was checked and never changes. |
| Protocol | `protocol` | Every write: who, when, on which occasion, why, on which evidence. Append-only. |
| Event | `event` | Every search, display and reported use. Append-only; the basis of all statistics. |

### Verification and status of an answer

| Verification | Meaning |
|---|---|
| `logic` | A test or command showed exactly this, and the output is in the evidence. |
| `human` | The user confirmed exactly this, and the message is in the evidence. |
| `self` | The agent's own judgement, e.g. from reading code. |
| `none` | Not verified. |

An answer is `active` or `invalidated`. It is never overwritten or deleted: a correction creates a new answer that
**supersedes** the old one, and the old one becomes `invalidated`. The status `refuted` exists in the schema, but
nothing sets it yet.

## 2. How entries come about

```mermaid
flowchart TB
    work["reasoner solves a task"] --> report["reasoner sends one report"]
    transcript["Hooks copy the transcript,<br/>secrets redacted"] --> evidence[("Evidence")]
    report --> check["memory agent looks for the<br/>quoted check in the evidence"]
    evidence --> check
    check -- "found" --> verified["logic or human"]
    check -- "not found" --> self["self"]
    verified --> map["Map each question:<br/>known, or new with a reason"]
    self --> map
    map --> write["record_report<br/>all or nothing"]
    write --> trust{"Source trusted?"}
    trust -- "yes" --> main[("memory.db")]
    trust -- "no" --> quarantine[("quarantine.db")]
```

1. **Evidence.** The `Stop` hook copies the new part of the transcript after each turn, the `UserPromptSubmit` hook
   catches up on anything missed. Only the conversation is kept, known secret formats are redacted, images are left out.
2. **Report.** The `reasoner` reports when the task needed investigation, an assumption turned out wrong, something
   specific to the project was learned, or memory entries were used. Trivial tasks are not reported. The report names
   the task, the criterion, the hypotheses, the result, the check quoted word for word, and the memories used with
   whether they helped. If a report is missing after the memory was asked or after substantial work (5 tool calls or 1
   failed one), the `Stop` hook reminds; it reminds
   again only after further work or memory use. A profile can name a sentence for "nothing to report" that avoids it.
3. **Check.** The `memory` agent looks for the quoted output or user message in the evidence. Without it the entry is
   only `self`. This is a rule for the agent: the service enforces only that a `logic` or `human` entry names an
   existing piece of evidence, not that the evidence shows the claim.
4. **Mapping.** For each question the agent searches first. A known question is reused, and a new phrasing becomes an
   alias. A new question needs a reason why none of the existing ones fits.
5. **Solution path.** The report lists every question as a numbered step, with what raised it, and every answer,
   hypothesis and lesson names its step (section 3). The service rejects a report with a gap in the path.
6. **New or updated?** If the memory has no answer for this context, a new answer is created. If an active answer is
   outdated or incomplete, the new one supersedes it.
7. **Writing.** `record_report` writes all knowledge in one transaction, each entry with its justification. An invalid
   entry or a detected secret rejects the whole report.
8. **Quarantine.** Only `own_execution`, `test` and `human` sources can be trusted (`high`, `medium`). Everything else
   is `low` or `unknown`, and its answers go to the quarantine. They are not searched (only their number is shown at the
   question), and nothing can release them yet; `make quarantine-ls` lists them. Their question and source are in the
   main store.
9. **After the write.** New questions, aliases, lessons and the case are indexed for the search, the case joins a similar task
   family, and the reported uses are recorded as events. A use with an unknown id gives only a warning and is missing
   from the statistics.

Aliases and glossary terms can also be written outside a report, when the `memory` agent answers a question.

Only sessions started with `sq-reasoner` take part; a plain `claude` session neither reads nor writes the memory.
Without a running daemon nothing is captured, found or stored.

## 3. How entries are used again

There are two ways. Both find and rank entries with the same code.

| | Hint | Question |
|---|---|---|
| Started by | every prompt of the user (hook) | the `reasoner`, before a non-trivial task and when knowledge is missing |
| Result | up to 5 titles with id and verification (lessons: standing; refuted ones are left out), plus glossary terms, at most 600 characters | 0 to 5 judged entries with content, fit, difference and a verdict (`sufficient`, `partial`, `insufficient`) |
| Judged by | a threshold (score from 0.5) | the `memory` agent, which reads promising entries in full |
| Silent when | nothing reaches the threshold and no term matches, or it takes longer than 1.5 s | never; it answers `insufficient` |

The search has two steps in the daemon:

1. **Find** up to 50 candidates by exact alias, full text and vectors. Left out are answers and lessons that are not
   active, not valid at this time, or whose context contradicts the question (same parameter, other value), and the
   quarantine. One question adds at most 10 lessons, 5 by their own match and 5 by their standing.
2. **Rank** them. The reranker judges how well each fits, and the quality of the entry (section 5) decides between
   similar ones; a confirmed lesson counts like `logic`, a refuted one like `none`. The `memory` agent asks for 10 results. The last 2 places can go to entries that were shown fewer than
   3 times, so that new entries get a chance.

The found entry is data, not an instruction: the `reasoner` checks whether it fits and names it in its next report as
used, with `yes` (helped), `neutral` or `no` (misled). **Only this report turns a found entry into a used one.**

### How each content is found

| Content | Found by the search through | Reused as |
|---|---|---|
| Answer | full text of its content; meaning and full text of its question and aliases | hint and search result |
| Case | meaning and full text of its task | hint and search result: what was done and how it ended |
| Lesson | meaning and full text of its condition and content; its question and aliases | hint (condition and standing) and search result |
| Question | same as its answers | search result only if it has no usable answer or lesson; never in a hint |
| Hypothesis | **not searchable** | shown when the `memory` agent reads its case with `get`. If the cause of a failure can matter again, the agent also puts it into an answer, which is searchable |
| Source, evidence | not searchable | shown with the answer or case; the evidence text through `get_raw_evidence` |
| Term | exact term in the prompt or question | hint and `lookup_terms`; keeps wording consistent |
| Category | not searchable | ranking signal, only if the search names categories |
| Family, `follows` | not searchable | shown with the case; no longer used by `make stats` |

Answers have no vector of their own. So the wording of the question decides whether an answer is found by meaning.

To look at entries yourself, ask in an `sq-reasoner` session, e.g. "Ask the memory what it knows about X". Such a search
is recorded like any other, so it raises the exposures of what it finds.

### The solution path of a case

Every case records how the user's input led to questions, their solutions and further questions. Each question is a
numbered step:

| Part of a step | Stored in | Meaning |
|---|---|---|
| Question | `case_question`: `question_id`, `asked` | the stored question, and how it was asked in this case with its actual values. The same question can be a step again. |
| Origins | `case_question.user_input`, `case_origin` | at least one: the user's words, every earlier step whose solution led to it, questions of the case before (`follows`); several if they raised it together |
| Attempts | `hypothesis.position` | what was tried, and why it failed |
| Solutions | `case_solution` | answers and lessons found in this case (`new`) and answers, lessons or cases known before; none means that the question stayed open |

So one solution can lead to several further questions, and following the origins back ends at an input of the user, if
need be through the case before (for cases from schema version 3 on). `make path` shows the latest case, `make path
CASE=<id>` a certain one:

```text
case: case_1  2026-12-30T09:12:00Z  outcome: success
task: 'Fix the login of the billing page'

1. 'Which authentication does the billing API require?'
   question: 'Which authentication does {api} require?'
   raised by: user input 'Der Login geht nicht mehr'
   tried: 'Basic auth is enough' (refuted: 'the API changed')
   solved by: ans_1 (new) {'api': 'billing'} 'An OAuth bearer token'
   led to: 2

2. 'Where does the web shop get its token for the billing API?'
   question: 'Where does {app} get its token for {api}?'
   raised by: the solution of 1
   solved by: ans_2 (known) {'app': 'web shop'} 'From the vault entry billing'
```

- **What is checked:** the service rejects a report without steps, a step without an origin, and an answer, hypothesis
  or lesson without a step. Whether an origin is right, a known item really solved the question or a question is missing, it
  cannot know: that is the word of the agents. The transcript of the case shows it (`get_raw_evidence`).
- **Several origins:** if two solutions together led to a question, it is linked with both of them:
  `raised by: the solution of 1 and the solution of 2`.
- **Quarantine:** a solution from an untrusted source appears with its id and `in quarantine`, never with its content.
  A search and `get` name the number of such answers at the question (`quarantined_answers`), so it does not look open.
- **Old cases:** cases from before version 3 mostly show `raised by: not recorded`. They are not filled in later.

## 4. Which events are recorded

| Event | Recorded when | Belongs to |
|---|---|---|
| `question_asked` | the `memory` agent searches (once per search; a hint does not count) | best matching question |
| `candidate` | step 1 of such a search found it | entry or question |
| `scored`, `returned` | it is in the ranked result of such a search, handed to the `memory` agent | entry or question |
| `shown_in_hint` | it appeared in a hint | entry |
| `hint_silent` | no hint was given (`no_match` or `timeout`) | session |
| `hint_followed` | an entry of the last hint came back in a search of the same session | entry |
| `feedback` | a report names it as used, with `yes`, `neutral` or `no` and how that was verified | entry |
| `used` | in addition to `feedback`, but **only for `yes`** | entry |
| `confirmed` | an answer was stored with `logic` or `human` | answer |
| `report_reminded` | the `Stop` hook reminded of a missing report | session |
| `capture_skipped`, `post_write_failed` | a capture or a step after a write failed | session |

- Every event has a time, the session and `run_kind`: `real` or `evaluation`. The two are never mixed.
- `returned` means "handed to the `memory` agent", not "passed on to the `reasoner`".
- `hint_followed` is too high as a measure of interest: searches of the `memory` agent while it writes a report count
  too.
- `passed_to_stage3`, `refuted` and `mapping_corrected` are defined, but nothing records them yet.

## 5. Statistics per entry

`get` on an answer, case or lesson returns them (`Statistics.item_stats`):

| Value | Calculation |
|---|---|
| `retrieved` | number of `candidate` events |
| `returned` | number of `returned` events |
| `exposures` | `shown_in_hint` + `returned` |
| `used` | number of `used` events |
| `helped`, `harmed` | `feedback` with `yes` or `no`, separately per verification; `neutral` counts in neither |
| `confirmed` | number of `confirmed` events, per verification |
| `refuted` | number of `refuted` events, so always empty today |
| `last_used_at`, `last_confirmed_at` | time of the latest `used` or `confirmed` event |

`Statistics.question_stats` (how often a question was asked, in total and in the last 30 days, and its phrasings) exists
too, but nothing calls it yet.

The values per entry belong to one version of an answer. An answer that supersedes another starts at zero.

### Effect on the ranking

**Proven usefulness** is the share of exposures that helped, estimated cautiously:

```text
proven = 0.7 * W(helped with logic or human, exposures) + 0.3 * W(helped with self, exposures)

W(k, n) = (p + z²/2n - z * sqrt(p(1-p)/n + z²/4n²)) / (1 + z²/n)     with p = k/n, z = 1.96
```

`W` is the lower bound of the Wilson interval. `k` is capped at the number of exposures, and help verified as `none`
does not count. The bound keeps small samples from winning: 1 of 1 gives 0.21, 45 of 50 gives 0.79.

**Quality** is the weighted mean of the signals that apply:

| Signal | Weight | Value |
|---|---|---|
| Verification | 0.15 | `logic` 1.0, `human` 0.9, `self` 0.3, `none` 0.1 |
| Proven usefulness | 0.15 | see above |
| Source trust | 0.10 | `high` 1.0, `medium` 0.6, `low` and `unknown` 0.2; answers only |
| Category | 0.05 | overlap with the categories of the search; left out if it names none, which is the normal case today |
| Recency | 0.05 | 1.0; for volatile questions halved every 180 days |

**Order and score:**

```text
order = ln(r / (1 - r)) + 2 * quality          r = relevance from the reranker, 0 to 1
score = weighted mean of r (weight 0.5) and the signals above
```

The order decides the position, the score only whether an entry appears in a hint (from 0.5). The weights are estimates
and not calibrated yet.

**Example:** an answer with relevance 0.6, `logic`, trust `high`, not volatile, 10 exposures, 3 times helped (`self`),
search without categories:

```text
W(3, 10) = 0.108      proven = 0.3 * 0.108 = 0.032
quality  = (0.15 * 1 + 0.10 * 1 + 0.15 * 0.032 + 0.05 * 1) / 0.45 = 0.68
order    = ln(0.6 / 0.4) + 2 * 0.68 = 1.76
score    = (0.5 * 0.6 + 0.15 + 0.10 + 0.15 * 0.032 + 0.05) / 0.95 = 0.64  -> can appear in a hint
```

## 6. Statistics of real use: `make stats`

It answers one question: does work recur often enough for a memory to pay off (H1 in `HYPOTHESIS.md`)?

### The rule

- A Jira ticket is not a task here but a parent of many **subtasks**. A subtask can recur within a ticket and in others.
- A **subtask** is a step of a case (section 3) whose answer the memory did not have: the case created at
  least one **new** entry for it, an answer or a lesson. Everything below about answers holds for lessons too.
- Every new answer counts, whatever its verification and the outcome of the case.
- **Looking up** stored knowledge is no subtask. It only shows that the entry is used.
- **Updating** an entry (an answer that supersedes another) is no subtask either.
- A subtask was **needed again** if a later report says that its answer, or an answer that superseded it, helped
  (`used`).

| What happens | New subtask? | Effect |
|---|---|---|
| "Is ticket X implemented?" has no entry, the answer is found and stored | yes | subtasks + 1 |
| The same question for ticket X later, the entry answers it and helped | no | the first subtask counts as needed again |
| The same question for ticket Y, its answer has to be found | yes | subtasks + 1, question answered before + 1 |
| The entry for ticket X is outdated and gets corrected | no | the new version belongs to the same subtask |
| Tickets X and Y are two steps of one case, both answers have to be found | yes, two | subtasks + 2, question answered before + 1 |
| One step gets two new answers | yes, one | subtasks + 1 |
| The entry is found, but the report calls it `neutral` or does not name it | no | not needed again |

### The output

| Line | Calculation |
|---|---|
| `counting from` | Fixed start, `COUNTING_FROM` in `cli.py`. Cases recorded earlier do not count. |
| `cases with a new entry` | Cases since then with at least one subtask |
| `subtasks` | Steps with at least one new answer. It makes no difference whether steps are reported in one case or in several. |
| `needed again` | Subtasks with at least one `used` event on one of their answers or on a later version of them |
| `from another session` | Those of them used from another session than the one that found the answer |
| `rate` | `needed again / subtasks`, 0 without subtasks |
| `question answered before` | Subtasks whose question an earlier step or case had already answered newly, cases before the start included |
| `threshold reached` | `yes` from 40 cases with a new entry on |

All these lines leave out the cases of the automatic system Gambler (category `gambler`), and a use by them does not
make another case's subtask `needed again`. They do not decide, and follow in a block of their own once there are any.

`make stats CATEGORY=<name>` prints the numbers again for the cases with this category and for all others. Subtasks and
cases of both parts add up to all cases, the automatic ones included. Uses count there whoever made them.
`question answered before` looks at the earlier cases of every category.

Only real use counts (`run_kind = real`), and only answers in the main store that a report created.

### Example

Case 1 finds new answers to questions A and B. Case 2 uses the answer to A (it helped) and finds a new answer to C. Case
3 uses nothing and corrects the answer to B.

```text
cases with a new entry = 2     (cases 1 and 2; case 3 only corrected an entry)
subtasks               = 3     (A, B, C)
needed again           = 1     (A)
rate                   = 1 / 3 = 0.33
```

### Reading the result

- **Decision:** after 40 cases with a new entry, a rate below 20 % means stop and rethink.
- **The rate is cautious:** entries of the latest cases had no time to be used yet.
- **Duplicates count:** if the agent overlooks an entry, or writes a new one instead of an update, that is a new
  subtask.
- **Use is self-reported:** the `reasoner` says what helped. Before a decision, check the uses that matter in the
  transcripts.
- **Within one session** the knowledge may still have been in the context. That is why the uses from another session are
  shown separately.
- **Many questions answered before but a low rate** point at a search that misses entries, or at questions that recur
  with other parameters.
- The rate shows that work recurs, not that the memory makes it better or cheaper. That is measured by the evaluation
  (`HYPOTHESIS.md`).

## 7. Where to find it in the code

| Topic | Code |
|---|---|
| Tables and constraints | `src/silly_questions/store/schema.sql`, `store/db.py` |
| Writing, reports | `write/service.py`, `write/report.py` |
| Evidence and redaction | `capture/` |
| Solution path | `retrieval/path.py`, `write/report.py` |
| Lessons and their standing | `retrieval/lessons.py`, `write/service.py` |
| Search, ranking, hint | `retrieval/candidates.py`, `retrieval/ranking.py`, `retrieval/hint.py` |
| Recording events | `events/recorder.py`, `daemon/operations.py` |
| Statistics | `events/statistics.py`, `cli.py` |
| Rules for the agents | `agents/reasoner.md`, `agents/memory.md` |
