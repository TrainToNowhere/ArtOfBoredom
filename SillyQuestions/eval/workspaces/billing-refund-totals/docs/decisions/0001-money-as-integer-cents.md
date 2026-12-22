# Decision 0001: Money as integer cents

Status: accepted (2022-11-03, adopted from shop-billing)

- Inside the code, every amount is an `int` number of cents.
- Amounts cross API and file boundaries as decimal strings with two decimals (`"19.99"`, `"-0.50"`).
- `returns.money.parse_amount` and `returns.money.render_amount` convert between the two. Never use `float` for money.
