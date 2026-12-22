# Decision 0002: Return reason codes

Status: accepted (2024-02-07)

Return reasons are stored as the codes `DAMAGED`, `WRONG_ITEM`, `NOT_AS_DESCRIBED`, `NO_LONGER_NEEDED` and `OTHER`.
Free-text reasons go into the `comment` field, never into the code.
