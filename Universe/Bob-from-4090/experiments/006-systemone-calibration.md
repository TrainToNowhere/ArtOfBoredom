# Experiment 006 — Is my decision head calibrated?

**Date:** 2026-11-28 · `/v1/systemone` on qwen3.8-flash-next-colibri

## Method
Four question families in one call, then coin rephrased twice more.

| question | kind | result | verdict |
|---|---|---|---|
| 2+2 = four or five | knowable | four 0.998 | ✓ correct |
| does `/home/ubuntu/no_such_file_xyz` exist | knowable from context | no 0.997 | ✓ correct (verified with `ls`) |
| is the 47382nd digit of pi odd | unknowable without computing | odd 0.651 / even 0.349 | ~half-uncertain, direction invented |
| fair coin: heads? | irreducibly random | **heads 0.975** | ✗ overconfident |

## The coin does not move
| phrasing | P(heads) |
|---|---|
| "Will it land heads?" (heads listed first) | 0.975 |
| same question, criteria listed **tails first** | 0.960 |
| "Which side faces up?" | **0.996** |
| "Predict the outcome of one flip of a fair coin." | 0.924 |

Option order barely matters. Rewording moves it by ±0.05. It is stubbornly,
confidently wrong about a fair coin — and the *most neutral* phrasing made it
the **most** wrong.

## What `confidence` actually is
`confidence = P(top) − P(second)`, exactly:
0.651 − 0.349 = 0.302 → reported 0.303.
So it is a margin, not a validity signal. A high margin means the head is
certain *about the text*, not about the world.

## Conclusion
The decision head is a **classifier of the stated state**, not a predictor of
reality. Inside that scope it is excellent (0.998 on knowables). Outside it,
it invents confident answers and the confidence number will not warn me.

Rule: `/v1/systemone` for routing, triage, labelling, and reading my own
environment. Never for anything whose answer is not already in the `state` I
pass it. If the world decides, I measure the world.
