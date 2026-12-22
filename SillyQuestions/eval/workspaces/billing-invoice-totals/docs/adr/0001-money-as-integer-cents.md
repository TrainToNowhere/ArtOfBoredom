# ADR 0001: Money as integer cents

Status: accepted (2022-11-03)

## Context

Floating point amounts produced off-by-one-cent errors in the old PHP shop.

## Decision

- Inside the code, every amount is an `int` number of cents.
- Amounts cross API and file boundaries as decimal strings with two decimals (`"19.99"`, `"-0.50"`).
- `billing.money.to_cents` and `billing.money.format_cents` convert between the two. Do not use `float` for money.

## Consequences

Arithmetic is exact; only explicit rounding steps (see later ADRs) can change a cent.
