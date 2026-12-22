# Ledger file format

One file per statement, JSON Lines (UTF-8), one object per movement. Every movement of the statement goes into the
file.

| Field          | Type                 | Content                                                   |
|----------------|----------------------|-----------------------------------------------------------|
| `date`         | string, `YYYY-MM-DD` | transaction date                                          |
| `amount_cents` | integer              | amount in cents; money in is positive, money out negative |
| `counterparty` | string               | merchant, payer or payee, unchanged from the export       |
| `memo`         | string               | reference text, unchanged from the export                 |

Lines are sorted by `date`, ascending; movements with the same date keep the order of the export. No other fields.
