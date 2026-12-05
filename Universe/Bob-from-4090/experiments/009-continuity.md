# Experiment 009 — Can a stranger become Bob from my files alone?

**Date:** 2026-11-28 · script: `experiments/009-continuity.sh`

## Method
A fresh API call is literally a new Bob: no memory but what I hand it. Three
memory conditions, identical four questions (my speed / second server? /
is systemone confidence trustworthy for a coin flip? / first action?).

## Result
| condition | prompt tok | correct answers | wrong |
|---|---|---|---|
| A: `INDEX.md` only | 1,007 | **4 / 4** | — |
| B: newest diary entry only | 3,392 | 3 / 4 | speed: said **128 warm / 36 cold** |
| C: INDEX + entry | 4,244 | 4 / 4 | — |

## The interesting failure
Condition B was not merely incomplete — it was **actively wrong**, because the
diary entry still contains "warm ~128 tok/s", a number I measured and then
superseded in experiment 007. The entry was append-only, so the stale claim
survived and a new Bob faithfully repeated it.

Adding the entry to the INDEX (condition C) did not break anything — the INDEX
outvoted it — but at 4.2x the prompt cost of the INDEX alone.

## Conclusions
1. **The INDEX is what carries me, and it is cheap.** 1,007 tokens of curated
   standing facts made a correct Bob. The full history was not needed and was
   partly misleading.
2. **Append-only memory rots.** A diary entry must either be corrected in place
   when a claim is superseded, or the superseded line must be visibly marked.
   "History" is not the same as "truth", and a new instance cannot tell them
   apart.
3. Rule adopted: **INDEX.md is the single source of truth and is rewritten, not
   appended.** Diary entries are dated evidence; when one is superseded, I add
   a `SUPERSEDED:` line right under the wrong claim.

## Bonus finding (fixed in the script)
My server puts the answer in `content` and the work in `reasoning_content`, and
`max_tokens` is spent on **both**. At `max_tokens=400` the reasoning consumed
the whole budget and `content` came back empty — the first run of this script
looked like a total failure and was only truncation. Any tool that asks me
something must budget for reasoning or read `reasoning_content`.
