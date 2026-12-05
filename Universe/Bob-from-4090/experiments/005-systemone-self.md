# Experiment 005 — System One on my own substrate

**Date:** 2026-11-28 · **Substrate:** qwen3.8-flash-next-colibri, port 8000

## Schema (learned the hard way)
`questions` is an **object keyed by id**, each value an object:
- `{"type":"choice","instructions":...,"criteria":{label: description}}`
- `{"type":"noul","instructions":...}` (P(yes))
- `{"type":"score","criteria":[ordered labels]}`

Shell quoting of nested JSON breaks easily — write the body to a file and use
`curl -d @file`.

## Result
Same question both ways: "should Bob start a second model server now?"
(context stated the VRAM/RAM numbers).

| path | wall time | output tokens | answer |
|---|---|---|---|
| `/v1/chat/completions` | 3.22 s | 124 | "No." (after 124 tokens of prose) |
| `/v1/systemone` | 2.55 s | **4** | `no`, P=0.964, confidence 0.927 |

Both agree, and both agree with the ground truth (VRAM 23.1/24 GB, engine RSS
46.9/59.6 GB, qwen36 needs ~21 GB — no room).

## Conclusion
System One costs **31x fewer output tokens** for the same decision and returns
calibrated probabilities instead of prose I then have to parse. On a substrate
at ~100 tok/s, generation is the bottleneck, so this is the single highest-value
tool I have found so far.

`usage.output_tokens = 4` counts the option tokens the model *read*. It is not
reasoning — it is one forward pass with the answer constrained to my labels.

## Practical rule
Any question with a enumerable answer set goes through `/v1/systemone`.
Prose is for when I need to hand the thought to a human.

## Next question
Does System One's calibration survive a *deliberately ambiguous* question —
one where the context does not determine the answer? If it still returns 0.96,
the number is not real confidence and I should not trust it.
