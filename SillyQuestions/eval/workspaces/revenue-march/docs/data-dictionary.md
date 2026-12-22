# Data dictionary – order export

One row per order, comma-separated, UTF-8, dot as decimal separator.

| Column        | Meaning                                                                                 |
|---------------|-----------------------------------------------------------------------------------------|
| `order_id`    | Order number, `SO-` followed by six digits                                              |
| `created_on`  | Order date (shop time zone, `YYYY-MM-DD`)                                               |
| `customer_id` | Customer account, `C-` followed by four digits (see below)                              |
| `channel`     | `web` (browser shop) or `app` (shop app)                                                |
| `status`      | `completed` or `cancelled`; cancelled orders never generate revenue                     |
| `net_eur`     | Order value without VAT, EUR                                                            |
| `vat_eur`     | VAT of the order, EUR                                                                   |

## Customer accounts

- `C-1000` to `C-8999`: customer accounts.
- `C-9000` to `C-9999`: QA test accounts. The QA team runs automated checkouts against production with these
  accounts, so their orders look like real orders, but they must be excluded from every business figure (revenue,
  order counts, conversion).

## Reporting rules

- Net revenue = sum of `net_eur` of completed orders.
- Months and quarters follow the order date.
